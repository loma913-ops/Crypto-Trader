"""Unit tests for KrakenSpotAdapter public REST parsing, rate limiting, retries, and trade aggregation."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any
import httpx
import pytest

from adapters.base import ExchangeAPIError, TradeTick
from adapters.kraken import KrakenSpotAdapter, normalize_kraken_asset, parse_kraken_ohlc
from backtest.fetch_candles import (
    aggregate_trades_to_candles,
    count_candle_gaps,
    download_all,
    fetch_symbol_history_from_trades,
    load_cached_candles,
)
from config import ExchangeConfig, load_config
from ops.rate_limit import TokenBucketRateLimiter


def _test_exchange_config() -> ExchangeConfig:
    return ExchangeConfig(
        name="kraken",
        base_url="https://api.kraken.com",
        quote_currency="USDC",
        watchlist=("BTC_USDC", "ETH_USDC"),
        candle_interval="HOUR_1",
        candle_interval_seconds=3600,
        request_timeout_seconds=10,
        max_retries=2,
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


_ASSET_PAIRS_PAYLOAD = {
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
        "XBTUSDC.d": {
            "altname": "XBTUSDC.d",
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


_ASSETS_PAYLOAD = {
    "error": [],
    "result": {
        "XXBT": {"aclass": "currency", "altname": "XBT", "decimals": 10, "status": "enabled"},
        "XETH": {"aclass": "currency", "altname": "ETH", "decimals": 10, "status": "deposit_only"},
        "USDC": {"aclass": "currency", "altname": "USDC", "decimals": 8, "status": "funding_temporarily_disabled"},
        "ETH.S": {"aclass": "currency", "altname": "ETH.S", "decimals": 10, "status": "enabled"},
    },
}


def test_normalize_kraken_asset_handles_legacy_and_skips_earn_suffixes() -> None:
    assert normalize_kraken_asset("XXBT") == "BTC"
    assert normalize_kraken_asset("XBT") == "BTC"
    assert normalize_kraken_asset("XETH") == "ETH"
    assert normalize_kraken_asset("ZUSD") == "USD"
    assert normalize_kraken_asset("USDC") == "USDC"
    assert normalize_kraken_asset("ETH.S") is None
    assert normalize_kraken_asset("BTC.B") is None
    assert normalize_kraken_asset("USDC.F") is None


def test_kraken_429_respects_retry_after_and_parses_public_endpoints() -> None:
    calls: dict[str, int] = {}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls[path] = calls.get(path, 0) + 1
        if path == "/0/public/SystemStatus":
            return httpx.Response(200, json={"error": [], "result": {"status": "online"}})
        if path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS_PAYLOAD)
        if path == "/0/public/OHLC":
            if calls[path] == 1:
                return httpx.Response(429, headers={"Retry-After": "0.02"}, text="rate limit")
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        "XBTUSDC": [
                            [1700003600, "37200.0", "37400.0", "37150.0", "37350.0", "37280.0", "10.0", 50],
                            [1700000000, "37000.0", "37500.0", "36800.0", "37200.0", "37100.0", "20.0", 90],
                            # Uncommitted bar > last (1700003600) must be dropped automatically
                            [1700007200, "37350.0", "37600.0", "37300.0", "37550.0", "37400.0", "2.0", 5],
                        ],
                        "last": 1700003600,
                    },
                },
            )
        if path == "/0/public/Depth":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        "XBTUSDC": {
                            "asks": [["95100.5", "1.2", 1700003610]],
                            "bids": [["95099.5", "2.5", 1700003609]],
                        }
                    },
                },
            )
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    now_s = [0.0]

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        now_s[0] += sec

    limiter = TokenBucketRateLimiter(100.0, 100, clock=lambda: now_s[0], sleeper=fake_sleep)
    adapter = KrakenSpotAdapter(
        _test_exchange_config(),
        http_client=client,
        rate_limiter=limiter,
        sleeper=fake_sleep,
    )

    rules = adapter.get_market_rules(["BTC_USDC", "ETH_USDC"])
    assert rules["BTC_USDC"].base_asset == "BTC"
    assert rules["BTC_USDC"].quote_asset == "USDC"
    assert rules["BTC_USDC"].price_scale == 1
    assert rules["BTC_USDC"].quantity_scale == 8
    assert rules["BTC_USDC"].min_amount == Decimal("0.5")
    assert rules["BTC_USDC"].min_quantity == Decimal("0.00005")
    assert rules["BTC_USDC"].is_tradable is True

    candles = adapter.get_candles("BTC_USDC", "HOUR_1", 10)
    assert len(candles) == 2
    assert [c.open_time_ms for c in candles] == [1700000000000, 1700003600000]
    assert candles[0].close_time_ms == 1700003599999
    assert candles[0].quote_volume == Decimal("20.0") * Decimal("37100.0")

    book = adapter.get_orderbook_top("BTC_USDC")
    assert book.best_bid == Decimal("95099.5")
    assert book.best_ask == Decimal("95100.5")
    assert book.timestamp_ms == 1700003610000
    assert calls["/0/public/OHLC"] == 2
    assert sleeps and sleeps[0] >= 0.02

    with pytest.raises(ExchangeAPIError, match="Missing Kraken API credentials"):
        adapter.get_balances()


def test_kraken_api_error_envelope_rate_limit_retries_and_non_retryable_fails_fast() -> None:
    calls = {"status": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/0/public/SystemStatus":
            calls["status"] += 1
            if calls["status"] == 1:
                return httpx.Response(200, json={"error": ["EAPI:Rate limit exceeded"], "result": {}})
            return httpx.Response(200, json={"error": [], "result": {"status": "maintenance"}})
        if request.url.path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS_PAYLOAD)
        return httpx.Response(400, text="bad request")

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    adapter = KrakenSpotAdapter(_test_exchange_config(), http_client=client, sleeper=lambda _: None)

    rules = adapter.get_market_rules(["BTC_USDC"])
    assert calls["status"] == 2
    assert rules["BTC_USDC"].is_tradable is False
    assert rules["BTC_USDC"].state == "MAINTENANCE"

    with pytest.raises(ExchangeAPIError, match="client error 400"):
        adapter._public_get("/0/public/Bad")


def test_kraken_currency_health_maps_asset_statuses() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/0/public/SystemStatus":
            return httpx.Response(200, json={"error": [], "result": {"status": "online"}})
        if request.url.path == "/0/public/Assets":
            return httpx.Response(200, json=_ASSETS_PAYLOAD)
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    adapter = KrakenSpotAdapter(_test_exchange_config(), http_client=client, sleeper=lambda _: None)

    health = adapter.get_currency_health(["BTC", "ETH", "USDC"])
    assert health["BTC"].trading_enabled is True
    assert health["BTC"].deposit_enabled is True
    assert health["BTC"].withdrawal_enabled is True
    assert health["BTC"].state == "NORMAL"

    assert health["ETH"].trading_enabled is False
    assert health["ETH"].deposit_enabled is True
    assert health["ETH"].withdrawal_enabled is False
    assert health["ETH"].state == "DEPOSIT_ONLY"

    assert health["USDC"].trading_enabled is True
    assert health["USDC"].deposit_enabled is False
    assert health["USDC"].withdrawal_enabled is False

    with pytest.raises(ExchangeAPIError, match="Assets not found"):
        adapter.get_currency_health(["DOGE"])


def test_kraken_trades_pagination_single_pass_aggregation_and_checkpoint_resume(tmp_path: Path) -> None:
    # Direct aggregation test with a zero-trade hour (hour 1) forward-filled cleanly
    ticks = [
        TradeTick(Decimal("100"), Decimal("1.5"), 0, "b"),
        TradeTick(Decimal("105"), Decimal("0.5"), 1_000_000, "s"),
        TradeTick(Decimal("98"), Decimal("2.0"), 2_000_000, "b"),
        TradeTick(Decimal("102"), Decimal("1.0"), 7_200_000, "b"),
    ]
    bars = aggregate_trades_to_candles(ticks, 3600, 0, 10_800_000)
    assert len(bars) == 3
    assert count_candle_gaps(bars, 3600) == 0
    assert bars[0].open == Decimal("100")
    assert bars[0].high == Decimal("105")
    assert bars[0].low == Decimal("98")
    assert bars[0].close == Decimal("98")
    assert bars[0].volume == Decimal("4.0")
    # Hour 1 (3_600_000) had 0 trades -> forward-filled flat at prev close (98) with 0 volume
    assert bars[1].open_time_ms == 3_600_000
    assert bars[1].open == Decimal("98")
    assert bars[1].high == Decimal("98")
    assert bars[1].low == Decimal("98")
    assert bars[1].close == Decimal("98")
    assert bars[1].volume == Decimal("0")
    assert bars[2].open_time_ms == 7_200_000
    assert bars[2].close == Decimal("102")

    # Paginated multi-interval + checkpoint test
    trade_calls: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS_PAYLOAD)
        if request.url.path == "/0/public/Trades":
            since = request.url.params.get("since")
            trade_calls.append(since)
            if since == "0":
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "result": {
                            "XBTUSDC": [
                                ["100", "1", 0.0, "b", "m", "", 1],
                                ["110", "2", 3600.0, "s", "l", "", 2],
                            ],
                            "last": "3600000000000",
                        },
                    },
                )
            if since == "3600000000000":
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "result": {
                            "XBTUSDC": [
                                ["120", "1", 7200.0, "b", "m", "", 3],
                                ["130", "1", 14400.0, "b", "m", "", 4],
                            ],
                            "last": "14400000000000",
                        },
                    },
                )
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
    adapter = KrakenSpotAdapter(_test_exchange_config(), http_client=client, sleeper=lambda _: None)

    ckpt = tmp_path / ".BTC_USDC_trades_checkpoint.json"
    by_iv = fetch_symbol_history_from_trades(
        adapter,
        "BTC_USDC",
        {
            "HOUR_1": (3600, 0, 14_400_000),
            "HOUR_4": (14400, 0, 14_400_000),
        },
        checkpoint_path=ckpt,
        checkpoint_every_pages=1,
    )
    assert trade_calls == ["0", "3600000000000"]
    assert not ckpt.exists()
    # 0, 3600, 7200 have trades; 10800 is forward-filled up to end_time_ms=14400
    assert len(by_iv["HOUR_1"]) == 4
    assert by_iv["HOUR_1"][3].volume == Decimal("0")
    assert len(by_iv["HOUR_4"]) == 1
    assert by_iv["HOUR_4"][0].high == Decimal("120")
    assert by_iv["HOUR_4"][0].volume == Decimal("4")


def test_download_all_incremental_update_only_fetches_from_last_cached_bar(tmp_path: Path) -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDC",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(cfg.backtest, candles_dir=str(tmp_path), history_days=1),
    )

    since_calls: list[str | None] = []
    t0 = 1_700_002_800_000  # Exact UTC hour boundary (23:00 UTC)
    t1 = t0 + 3_600_000
    t2 = t0 + 7_200_000
    t3 = t0 + 10_800_000
    now_holder = [t2]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/0/public/SystemStatus":
            return httpx.Response(200, json={"error": [], "result": {"status": "online"}})
        if request.url.path == "/0/public/AssetPairs":
            return httpx.Response(200, json=_ASSET_PAIRS_PAYLOAD)
        if request.url.path == "/0/public/Trades":
            since = request.url.params.get("since")
            since_calls.append(since)
            if int(since or "0") < t1 * 1_000_000:
                return httpx.Response(
                    200,
                    json={
                        "error": [],
                        "result": {
                            "XBTUSDC": [
                                ["100", "1", t0 / 1000, "b", "m", "", 1],
                                ["101", "1", t1 / 1000, "b", "m", "", 2],
                            ],
                            "last": str(t2 * 1_000_000),
                        },
                    },
                )
            if int(since or "0") >= t3 * 1_000_000:
                return httpx.Response(200, json={"error": [], "result": {"XBTUSDC": [], "last": str(t3 * 1_000_000)}})
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "result": {
                        "XBTUSDC": [
                            ["102", "2", t1 / 1000, "b", "m", "", 3],
                            ["105", "3", t2 / 1000, "b", "m", "", 4],
                            ["106", "1", t3 / 1000, "b", "m", "", 5],
                        ],
                        "last": str(t3 * 1_000_000),
                    },
                },
            )
        return httpx.Response(404)

    def _factory(ex_cfg: ExchangeConfig) -> KrakenSpotAdapter:
        client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
        return KrakenSpotAdapter(ex_cfg, http_client=client, sleeper=lambda _: None)

    # First run: full download up to t2
    download_all(cfg, now_ms_fn=lambda: now_holder[0], adapter_factory=_factory)
    initial = load_cached_candles(tmp_path, "BTC_USDC", "HOUR_1")
    assert [c.open_time_ms for c in initial] == [t0, t1]

    # Second run 1 hour later: incremental must start from last cached bar (t1)
    since_calls.clear()
    now_holder[0] = t3
    download_all(cfg, now_ms_fn=lambda: now_holder[0], adapter_factory=_factory)
    assert since_calls == [str(t1 * 1_000_000)]
    updated = load_cached_candles(tmp_path, "BTC_USDC", "HOUR_1")
    assert [c.open_time_ms for c in updated] == [t0, t1, t2]
    assert updated[1].close == Decimal("102")
    assert updated[2].close == Decimal("105")


def test_kraken_public_parsers_fail_fast_on_missing_fields() -> None:
    def _adapter_for(payload: Any) -> KrakenSpotAdapter:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/0/public/SystemStatus":
                return httpx.Response(200, json={"error": [], "result": {"status": "online"}})
            return httpx.Response(200, json=payload)

        client = httpx.Client(base_url="https://api.kraken.com", transport=httpx.MockTransport(handler))
        return KrakenSpotAdapter(_test_exchange_config(), http_client=client, sleeper=lambda _: None)

    bad_pairs = _adapter_for(
        {
            "error": [],
            "result": {
                "XBTUSDC": {
                    "base": "XXBT",
                    "quote": "USDC",
                    "pair_decimals": 1,
                    "status": "online",
                    # missing lot_decimals, ordermin, costmin
                }
            },
        }
    )
    with pytest.raises(ExchangeAPIError, match="Missing"):
        bad_pairs.get_market_rules(["BTC_USDC"])

    bad_assets = _adapter_for(
        {
            "error": [],
            "result": {
                "XXBT": {"aclass": "currency"}  # missing status
            },
        }
    )
    with pytest.raises(ExchangeAPIError, match="Missing 'status'"):
        bad_assets.get_currency_health(["BTC"])

    with pytest.raises(ExchangeAPIError, match="Unexpected Kraken OHLC row length"):
        parse_kraken_ohlc([1700000000, "100"], 3600)
