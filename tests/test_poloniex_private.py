"""Unit tests for PoloniexSpotAdapter HMAC-SHA256 signing, private endpoints, and write blocks."""

import base64
from decimal import Decimal
import hashlib
import hmac
import json
import httpx
import pytest

from adapters.poloniex import (
    ExchangeAPIError,
    PoloniexSpotAdapter,
    PrivateWriteBlockedError,
    sign_poloniex_request,
)
from config import ExchangeConfig
from ops.rate_limit import TokenBucketRateLimiter


def _exchange_cfg() -> ExchangeConfig:
    return ExchangeConfig(
        name="poloniex",
        base_url="https://api.poloniex.com",
        quote_currency="USDT",
        watchlist=("BTC_USDT",),
        candle_interval="HOUR_4",
        candle_interval_seconds=14400,
        request_timeout_seconds=5,
        max_retries=1,
        retry_backoff_seconds=0.0,
        max_retry_delay_seconds=1.0,
        rate_limit_requests_per_second=10.0,
        rate_limit_burst=10,
        candles_per_page=500,
        recv_window_ms=5000,
        private_rate_limit_requests_per_second=10.0,
        private_rate_limit_burst=10,
        fee_estimate_pct=Decimal("0.002"),
        wallet_sync_lookback_seconds=3600,
        orderbook_depth_limit=5,
    )


def test_poloniex_hmac_sha256_get_and_post_signatures() -> None:
    secret = "my_test_secret"
    ts = 1700000000000

    sig_get = sign_poloniex_request(
        "GET",
        "/wallets/activity",
        api_secret=secret,
        timestamp_ms=ts,
        params={"start": "100", "end": "200"},
    )
    expected_get_str = "GET\n/wallets/activity\nend=200&signTimestamp=1700000000000&start=100"
    expected_get = base64.b64encode(
        hmac.new(secret.encode(), expected_get_str.encode(), hashlib.sha256).digest()
    ).decode()
    assert sig_get == expected_get

    body = '{"symbol":"BTC_USDT","side":"BUY"}'
    sig_post = sign_poloniex_request(
        "POST",
        "/smartorders",
        api_secret=secret,
        timestamp_ms=ts,
        body_str=body,
    )
    expected_post_str = f"POST\n/smartorders\nrequestBody={body}&signTimestamp={ts}"
    expected_post = base64.b64encode(
        hmac.new(secret.encode(), expected_post_str.encode(), hashlib.sha256).digest()
    ).decode()
    assert sig_post == expected_post


def test_private_writes_blocked_when_disabled() -> None:
    client = httpx.Client(
        base_url="https://api.poloniex.com",
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])),
    )
    adapter = PoloniexSpotAdapter(
        _exchange_cfg(),
        api_key="k",
        api_secret="s",
        allow_private_writes=False,
        http_client=client,
    )
    with pytest.raises(PrivateWriteBlockedError):
        adapter.place_ioc_limit_order("BTC_USDT", "BUY", Decimal("0.01"), Decimal("50000"), "cid1")
    with pytest.raises(PrivateWriteBlockedError):
        adapter.create_stop_order("BTC_USDT", "SELL", Decimal("0.01"), Decimal("48000"), "cid2")
    # Read-only private calls still succeed when credentials are present.
    assert adapter.get_balances() == {}


def test_private_endpoints_roundtrip_and_429_handling() -> None:
    seen_requests: list[tuple[str, str, dict[str, str], str, dict[str, str]]] = []
    calls = {"balances": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            (
                request.method,
                request.url.path,
                dict(request.headers),
                request.content.decode("utf-8"),
                dict(request.url.params),
            )
        )
        if request.url.path == "/accounts/balances":
            calls["balances"] += 1
            if calls["balances"] == 1:
                return httpx.Response(429, headers={"Retry-After": "1"}, text="slow down")
            return httpx.Response(
                200,
                json=[
                    {
                        "accountType": "SPOT",
                        "balances": [
                            {"currency": "USDT", "available": "350.00", "hold": "0"},
                            {"currency": "BTC", "available": "0.002", "hold": "0"},
                        ],
                    }
                ],
            )
        if request.url.path == "/wallets/activity":
            return httpx.Response(
                200,
                json={
                    "deposits": [
                        {
                            "txId": "dep_1",
                            "currency": "USDT",
                            "amount": "50.0",
                            "status": "COMPLETE",
                            "timestamp": 1700000001,
                        }
                    ],
                    "withdrawals": [],
                },
            )
        if request.url.path == "/orders" and request.method == "POST":
            return httpx.Response(200, json={"id": "ord_99", "clientOrderId": "ent_1"})
        if request.url.path == "/orders/ord_99":
            return httpx.Response(
                200,
                json={
                    "id": "ord_99",
                    "clientOrderId": "ent_1",
                    "symbol": "BTC_USDT",
                    "side": "BUY",
                    "filledQuantity": "0.002",
                    "filledAmount": "100.00",
                    "avgPrice": "50000.00",
                    "fee": "0.20",
                    "feeCurrency": "USDT",
                    "state": "FILLED",
                },
            )
        if request.url.path == "/smartorders" and request.method == "POST":
            return httpx.Response(200, json={"id": "stp_1", "clientOrderId": "stp_c1"})
        if request.url.path == "/smartorders/stp_1" and request.method == "PUT":
            payload = json.loads(request.content.decode("utf-8"))
            assert payload["proceedOnFailure"] is False
            return httpx.Response(200, json={"id": "stp_2", "clientOrderId": "rat_c1"})
        if request.url.path == "/smartorders/stp_2" and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "stp_2",
                    "clientOrderId": "rat_c1",
                    "symbol": "BTC_USDT",
                    "side": "SELL",
                    "quantity": "0.002",
                    "stopPrice": "49000",
                    "state": "PENDING_NEW",
                },
            )
        return httpx.Response(404)

    now_val = [0.0]
    sleeps: list[float] = []

    def fake_clock() -> float:
        return now_val[0]

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        now_val[0] += sec

    limiter = TokenBucketRateLimiter(10.0, 10, clock=fake_clock, sleeper=fake_sleep)
    client = httpx.Client(base_url="https://api.poloniex.com", transport=httpx.MockTransport(handler))
    adapter = PoloniexSpotAdapter(
        _exchange_cfg(),
        api_key="key123",
        api_secret="sec123",
        allow_private_writes=True,
        http_client=client,
        private_rate_limiter=limiter,
        sleeper=fake_sleep,
        clock_ms=lambda: 1700000000000,
    )

    bals = adapter.get_balances()
    assert bals["USDT"].available == Decimal("350.00")
    assert bals["BTC"].total == Decimal("0.002")
    assert sleeps == [pytest.approx(1.0)]

    acts = adapter.get_wallet_activity(1700000000000, 1700000010000)
    assert len(acts) == 1
    assert acts[0].tx_id == "dep_1"
    assert acts[0].status == "COMPLETED"
    assert acts[0].timestamp_ms == 1700000001000
    wallet_req = next(r for r in seen_requests if r[1] == "/wallets/activity")
    assert wallet_req[4]["start"] == "1700000000"
    assert wallet_req[4]["end"] == "1700000010"

    fill = adapter.place_ioc_limit_order("BTC_USDT", "BUY", Decimal("0.002"), Decimal("50100"), "ent_1")
    assert fill.filled_qty == Decimal("0.002")
    assert fill.avg_price == Decimal("50000.00")

    stp = adapter.create_stop_order("BTC_USDT", "SELL", Decimal("0.002"), Decimal("48000"), "stp_c1")
    assert stp.smart_order_id == "stp_1"

    new_stp = adapter.replace_stop_order("stp_1", Decimal("49000"), "rat_c1")
    assert new_stp.smart_order_id == "stp_2"

    fetched = adapter.get_stop_order("stp_2")
    assert fetched is not None
    assert fetched.stop_price == Decimal("49000")
    assert fetched.state == "PENDING"

    # Verify required signing headers were attached.
    _, _, hdrs, _, _ = seen_requests[-1]
    assert hdrs["key"] == "key123"
    assert hdrs["signaturemethod"] == "hmacSHA256"
    assert hdrs["signatureversion"] == "2"
    assert hdrs["signtimestamp"] == "1700000000000"
    assert hdrs["recvwindow"] == "5000"


def test_poloniex_private_parsers_fail_fast_on_missing_fields() -> None:
    def _priv_adapter(handler: object) -> PoloniexSpotAdapter:
        client = httpx.Client(
            base_url="https://api.poloniex.com",
            transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        )
        return PoloniexSpotAdapter(
            _exchange_cfg(),
            api_key="k",
            api_secret="s",
            allow_private_writes=True,
            http_client=client,
            clock_ms=lambda: 1700000000000,
        )

    with pytest.raises(ExchangeAPIError, match="available"):
        _priv_adapter(
            lambda _: httpx.Response(200, json=[{"accountType": "SPOT", "balances": [{"currency": "BTC"}]}])
        ).get_balances()

    with pytest.raises(ExchangeAPIError, match="status"):
        _priv_adapter(
            lambda _: httpx.Response(200, json={"deposits": [{"txId": "d1", "currency": "USDT", "amount": "1", "timestamp": 1}], "withdrawals": []})
        ).get_wallet_activity(0, 1000)

    def _order_missing_fee_ccy(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/orders" and req.method == "POST":
            return httpx.Response(200, json={"id": "ord_1"})
        return httpx.Response(200, json={"id": "ord_1", "filledQuantity": "0.1", "filledAmount": "10", "fee": "0.02", "state": "FILLED"})

    with pytest.raises(ExchangeAPIError, match="feeCurrency"):
        _priv_adapter(_order_missing_fee_ccy).place_market_order("BTC_USDT", "SELL", Decimal("0.1"), "cid_m")

    with pytest.raises(ExchangeAPIError, match="stopPrice"):
        _priv_adapter(
            lambda _: httpx.Response(200, json={"id": "stp_1", "state": "PENDING_NEW", "quantity": "0.1"})
        ).get_stop_order("stp_1")
