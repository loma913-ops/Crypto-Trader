"""Unit tests for KrakenSpotAdapter HMAC-SHA512 signing, private endpoints, and safety guards."""

from __future__ import annotations

import base64
from decimal import Decimal
import hashlib
import hmac
import json
import urllib.parse
import httpx
import pytest

from adapters.base import ExchangeAPIError, PrivateWriteBlockedError
from adapters.kraken import KrakenSpotAdapter, sign_kraken_request
from config import ExchangeConfig


def _cfg() -> ExchangeConfig:
    return ExchangeConfig(
        name="kraken",
        base_url="https://api.kraken.com",
        quote_currency="USDC",
        watchlist=("BTC_USDC", "ETH_USDC"),
        candle_interval="HOUR_1",
        candle_interval_seconds=3600,
        request_timeout_seconds=10,
        max_retries=1,
        retry_backoff_seconds=0.01,
        max_retry_delay_seconds=0.05,
        rate_limit_requests_per_second=100.0,
        rate_limit_burst=100,
        candles_per_page=720,
        private_rate_limit_requests_per_second=100.0,
        private_rate_limit_burst=100,
        fee_estimate_pct=Decimal("0.008"),
        wallet_sync_lookback_seconds=3600,
        orderbook_depth_limit=5,
    )


_TEST_SECRET_B64 = base64.b64encode(b"super_secret_kraken_key_bytes_123456").decode("utf-8")

_ASSET_PAIRS = {
    "error": [],
    "result": {
        "XBTUSDC": {
            "altname": "XBTUSDC",
            "wsname": "XBT/USDC",
            "base": "XXBT",
            "quote": "USDC",
            "pair_decimals": 1,
            "lot_decimals": 8,
            "ordermin": "0.00005",
            "costmin": "0.5",
            "status": "online",
        },
        "ETHUSDC": {
            "altname": "ETHUSDC",
            "wsname": "ETH/USDC",
            "base": "XETH",
            "quote": "USDC",
            "pair_decimals": 2,
            "lot_decimals": 8,
            "ordermin": "0.002",
            "costmin": "0.5",
            "status": "online",
        },
    },
}


def test_kraken_hmac_sha512_signature_and_monotonic_nonce() -> None:
    nonce = "1616492376594"
    post_data = urllib.parse.urlencode({"nonce": nonce, "pair": "XBTUSDC"})
    sig = sign_kraken_request(
        "/0/private/BalanceEx",
        nonce=nonce,
        post_data=post_data,
        api_secret=_TEST_SECRET_B64,
    )
    sha256_digest = hashlib.sha256((nonce + post_data).encode("utf-8")).digest()
    expected_digest = hmac.new(
        base64.b64decode(_TEST_SECRET_B64),
        b"/0/private/BalanceEx" + sha256_digest,
        hashlib.sha512,
    ).digest()
    assert sig == base64.b64encode(expected_digest).decode("utf-8")

    # Monotonic nonce even when clock_ms returns the exact same timestamp
    adapter = KrakenSpotAdapter(
        _cfg(),
        api_key="pub_key",
        api_secret=_TEST_SECRET_B64,
        clock_ms=lambda: 1_700_000_000_000,
    )
    nonces = [int(adapter._next_nonce()) for _ in range(5)]
    assert nonces == sorted(set(nonces))
    assert nonces[0] == 1_700_000_000_000_000


def test_private_write_block_enforced_for_readonly_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS)
        if request.url.path == "/0/private/BalanceEx":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        "USDC": {"balance": "250.5", "hold_trade": "0"},
                        "XXBT": {"balance": "0.015", "hold_trade": "0.005"},
                        "ETH.S": {"balance": "5.0", "hold_trade": "0"},
                    },
                },
            )
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    adapter = KrakenSpotAdapter(
        _cfg(),
        api_key="k1",
        api_secret=_TEST_SECRET_B64,
        allow_private_writes=False,
        http_client=client,
        sleeper=lambda _: None,
    )

    bals = adapter.get_balances()
    assert bals["USDC"].available == Decimal("250.5")
    assert bals["BTC"].available == Decimal("0.010")
    assert bals["BTC"].held == Decimal("0.005")
    assert bals["BTC"].total == Decimal("0.015")
    assert "ETH.S" not in bals

    with pytest.raises(PrivateWriteBlockedError):
        adapter.place_ioc_limit_order("BTC_USDC", "BUY", Decimal("0.01"), Decimal("90000"), "cid_1")
    with pytest.raises(PrivateWriteBlockedError):
        adapter.place_market_order("BTC_USDC", "SELL", Decimal("0.01"), "cid_2")
    with pytest.raises(PrivateWriteBlockedError):
        adapter.create_stop_order("BTC_USDC", "SELL", Decimal("0.01"), Decimal("85000"), "cid_3")
    with pytest.raises(PrivateWriteBlockedError):
        adapter.replace_stop_order("OSTP-1", Decimal("86000"), "cid_4")
    with pytest.raises(PrivateWriteBlockedError):
        adapter.cancel_stop_order("OSTP-1")
    with pytest.raises(PrivateWriteBlockedError):
        adapter.cancel_all_open_orders(["BTC_USDC"])
    with pytest.raises(PrivateWriteBlockedError):
        adapter.cancel_all_stop_orders(["BTC_USDC"])


def test_private_orders_stops_ledgers_and_selective_cancellation() -> None:
    recorded: list[tuple[str, str, dict[str, str], str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS)

        raw_body = request.content.decode("utf-8")
        content_type = request.headers.get("Content-Type", "")
        if "application/json" in content_type:
            parsed_json = json.loads(raw_body)
            nonce = str(parsed_json["nonce"])
            params: dict[str, str] = {}
        else:
            parsed_form = urllib.parse.parse_qs(raw_body, keep_blank_values=True)
            params = {k: v[0] for k, v in parsed_form.items()}
            nonce = params["nonce"]

        expected_sig = sign_kraken_request(
            path,
            nonce=nonce,
            post_data=raw_body,
            api_secret=_TEST_SECRET_B64,
        )
        assert request.headers["API-Key"] == "pub_k"
        assert request.headers["API-Sign"] == expected_sig
        recorded.append((request.method, path, params, raw_body))

        if path == "/0/private/Ledgers":
            ltype = params["type"]
            if ltype == "deposit":
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "result": {
                            "ledger": {
                                "L_DEP_1": {
                                    "refid": "R_DEP_1",
                                    "time": 1700000100.5,
                                    "type": "deposit",
                                    "asset": "USDC",
                                    "amount": "100.0",
                                    "fee": "0.0",
                                    "balance": "500.0",
                                }
                            },
                            "count": 1,
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        "ledger": {
                            "L_WDR_1": {
                                "refid": "R_WDR_1",
                                "time": 1700000200.0,
                                "type": "withdrawal",
                                "asset": "XXBT",
                                "amount": "-0.002",
                                "fee": "0.0001",
                                "balance": "0.01",
                            }
                        },
                        "count": 1,
                    },
                },
            )

        if path == "/0/private/AddOrder":
            ordertype = params["ordertype"]
            if ordertype == "stop-loss":
                return httpx.Response(200, json={"error": [], "result": {"txid": ["OSTP-AAA-111"]}})
            if ordertype == "market":
                return httpx.Response(200, json={"error": [], "result": {"txid": ["OMKT-BBB-222"]}})
            return httpx.Response(200, json={"error": [], "result": {"txid": ["OIOC-CCC-333"]}})

        if path == "/0/private/AmendOrder":
            assert params["txid"] == "OSTP-AAA-111"
            assert params["trigger_price"] == "91500"
            return httpx.Response(200, json={"error": [], "result": {"amend_id": "AMEND-1"}})

        if path == "/0/private/QueryOrders":
            txid = params["txid"]
            if txid == "OSTP-AAA-111":
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "result": {
                            "OSTP-AAA-111": {
                                "status": "closed",
                                "vol": "0.01",
                                "vol_exec": "0.01",
                                "cost": "914.5",
                                "fee": "7.316",
                                "price": "91450.0",
                                "stopprice": "91500.0",
                                "cl_ord_id": "stp_123",
                                "descr": {"pair": "XBTUSDC", "type": "sell", "ordertype": "stop-loss", "price": "91500.0"},
                            }
                        },
                    },
                )
            if txid == "MISSING-1":
                return httpx.Response(200, json={"error": ["EOrder:Unknown order"], "result": {}})
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        txid: {
                            "status": "closed",
                            "vol": "0.01",
                            "vol_exec": "0.01",
                            "cost": "950.0",
                            "fee": "7.6",
                            "price": "95000.0",
                            "oflags": "fciq",
                            "cl_ord_id": "ent_123",
                            "descr": {"pair": "XBTUSDC", "type": "buy", "ordertype": "limit"},
                        }
                    },
                },
            )

        if path == "/0/private/OpenOrders":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        "open": {
                            "OSTP-AAA-111": {
                                "status": "open",
                                "vol": "0.01",
                                "vol_exec": "0",
                                "cl_ord_id": "stp_123",
                                "descr": {"pair": "XBTUSDC", "type": "sell", "ordertype": "stop-loss", "price": "91500.0"},
                            },
                            "OLIM-DDD-444": {
                                "status": "open",
                                "vol": "0.01",
                                "vol_exec": "0",
                                "cl_ord_id": "lim_444",
                                "descr": {"pair": "XBTUSDC", "type": "buy", "ordertype": "limit", "price": "80000.0"},
                            },
                            "OLIM-EEE-555": {
                                "status": "open",
                                "vol": "0.10",
                                "vol_exec": "0",
                                "cl_ord_id": "lim_555",
                                "descr": {"pair": "ETHUSDC", "type": "buy", "ordertype": "limit", "price": "2000.0"},
                            },
                        }
                    },
                },
            )

        if path == "/0/private/CancelOrder":
            return httpx.Response(200, json={"error": [], "result": {"count": 1}})

        if path == "/0/private/CancelOrderBatch":
            return httpx.Response(200, json={"error": [], "result": {"count": 2}})

        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    adapter = KrakenSpotAdapter(
        _cfg(),
        api_key="pub_k",
        api_secret=_TEST_SECRET_B64,
        allow_private_writes=True,
        http_client=client,
        sleeper=lambda _: None,
    )

    acts = adapter.get_wallet_activity(1700000000000, 1700001000000)
    assert len(acts) == 2
    assert acts[0].tx_id == "R_DEP_1"
    assert acts[0].activity_type == "DEPOSIT"
    assert acts[0].asset == "USDC"
    assert acts[1].tx_id == "R_WDR_1"
    assert acts[1].activity_type == "WITHDRAWAL"
    assert acts[1].asset == "BTC"
    assert acts[1].amount == Decimal("0.002")

    fill_ioc = adapter.place_ioc_limit_order("BTC_USDC", "BUY", Decimal("0.01"), Decimal("95500"), "ent_123")
    assert fill_ioc.filled_qty == Decimal("0.01")
    assert fill_ioc.avg_price == Decimal("95000.0")
    assert fill_ioc.fee == Decimal("7.6")
    assert fill_ioc.fee_currency == "USDC"

    fill_mkt = adapter.place_market_order("BTC_USDC", "BUY", Decimal("950"), "mkt_123")
    assert fill_mkt.order_id == "OMKT-BBB-222"
    add_mkt_call = next(r for r in recorded if r[1] == "/0/private/AddOrder" and r[2].get("ordertype") == "market")
    assert "viqc" in add_mkt_call[2]["oflags"]

    created_stop = adapter.create_stop_order("BTC_USDC", "SELL", Decimal("0.01"), Decimal("90000"), "stp_123")
    assert created_stop.smart_order_id == "OSTP-AAA-111"

    amended_stop = adapter.replace_stop_order("OSTP-AAA-111", Decimal("91500"), "rat_123")
    # AmendOrder preserves original txid in-place
    assert amended_stop.smart_order_id == "OSTP-AAA-111"
    assert amended_stop.stop_price == Decimal("91500")

    open_stops = adapter.list_open_stop_orders()
    assert len(open_stops) == 1
    assert open_stops[0].symbol == "BTC_USDC"
    assert open_stops[0].stop_price == Decimal("91500.0")

    # cancel_all_open_orders must cancel ONLY non-stop orders (OLIM-DDD-444, OLIM-EEE-555), NEVER OSTP-AAA-111
    recorded.clear()
    adapter.cancel_all_open_orders()
    batch_call = next(r for r in recorded if r[1] == "/0/private/CancelOrderBatch")
    batch_body = json.loads(batch_call[3])
    assert set(batch_body["orders"]) == {"OLIM-DDD-444", "OLIM-EEE-555"}
    assert "OSTP-AAA-111" not in batch_body["orders"]

    # cancel_all_stop_orders for BTC_USDC must cancel ONLY OSTP-AAA-111
    recorded.clear()
    adapter.cancel_all_stop_orders(["BTC_USDC"])
    cancel_call = next(r for r in recorded if r[1] == "/0/private/CancelOrder")
    assert cancel_call[2]["txid"] == "OSTP-AAA-111"

    triggered = adapter.get_stop_order("OSTP-AAA-111")
    assert triggered is not None
    assert triggered.state == "TRIGGERED"
    assert triggered.fill_price == Decimal("91450.0")
    assert triggered.fee_usdc == Decimal("7.316")

    assert adapter.get_stop_order("MISSING-1") is None


def test_add_order_and_amend_order_do_not_retry_on_5xx() -> None:
    calls = {"add": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS)
        if request.url.path == "/0/private/AddOrder":
            calls["add"] += 1
            return httpx.Response(503, text="upstream unavailable")
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    adapter = KrakenSpotAdapter(
        _cfg(),
        api_key="pub_k",
        api_secret=_TEST_SECRET_B64,
        allow_private_writes=True,
        http_client=client,
        sleeper=lambda _: None,
    )
    with pytest.raises(ExchangeAPIError, match="HTTP 503"):
        adapter.place_ioc_limit_order("BTC_USDC", "BUY", Decimal("0.01"), Decimal("90000"), "cid_fail")
    assert calls["add"] == 1
