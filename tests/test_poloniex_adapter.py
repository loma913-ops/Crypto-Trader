"""Unit tests for PoloniexSpotAdapter public REST parsing, rate limiting, and retry handling."""

from decimal import Decimal
import httpx
import pytest

from adapters.poloniex import ExchangeAPIError, PoloniexSpotAdapter
from config import ExchangeConfig
from ops.rate_limit import TokenBucketRateLimiter


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _exchange_cfg() -> ExchangeConfig:
    return ExchangeConfig(
        name="poloniex",
        base_url="https://api.poloniex.com",
        quote_currency="USDT",
        watchlist=("BTC_USDT",),
        candle_interval="HOUR_4",
        candle_interval_seconds=14400,
        request_timeout_seconds=5,
        max_retries=2,
        retry_backoff_seconds=1.0,
        max_retry_delay_seconds=10.0,
        rate_limit_requests_per_second=5.0,
        rate_limit_burst=5,
        candles_per_page=500,
        recv_window_ms=5000,
        private_rate_limit_requests_per_second=5.0,
        private_rate_limit_burst=5,
        fee_estimate_pct=Decimal("0.002"),
        wallet_sync_lookback_seconds=3600,
        orderbook_depth_limit=5,
    )


def test_poloniex_429_respects_retry_after_and_parses_responses() -> None:
    calls = {"markets": 0}
    clock = _FakeClock()
    limiter = TokenBucketRateLimiter(
        requests_per_second=5.0,
        burst=5,
        clock=clock,
        sleeper=clock.sleep,
    )

    seen_orderbook_limits: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/markets":
            calls["markets"] += 1
            if calls["markets"] == 1:
                return httpx.Response(429, headers={"Retry-After": "4"}, text="rate limit")
            return httpx.Response(
                200,
                json=[
                    {
                        "symbol": "BTC_USDT",
                        "baseCurrencyName": "BTC",
                        "quoteCurrencyName": "USDT",
                        "state": "NORMAL",
                        "symbolTradeLimit": {
                            "minAmount": "1",
                            "minQuantity": "0.00001",
                            "priceScale": 2,
                            "quantityScale": 6,
                        },
                    }
                ],
            )
        if request.url.path == "/markets/BTC_USDT/candles":
            return httpx.Response(
                200,
                json=[
                    [
                        "99000.00",
                        "101000.00",
                        "99500.00",
                        "100500.00",
                        "500000.00",
                        "5.0",
                        "0",
                        "0",
                        100,
                        1700014399000,
                        "100000",
                        "HOUR_4",
                        1700000000000,
                        1700014399999,
                    ]
                ],
            )
        if request.url.path == "/markets/BTC_USDT/orderBook":
            seen_orderbook_limits.append(request.url.params.get("limit"))
            return httpx.Response(
                200,
                json={
                    "ts": 1700014400000,
                    "bids": ["100499.50", "0.5", "100498.00", "1.0"],
                    "asks": ["100500.50", "0.4", "100501.00", "1.2"],
                },
            )
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.poloniex.com", transport=httpx.MockTransport(handler))
    adapter = PoloniexSpotAdapter(
        _exchange_cfg(),
        http_client=client,
        rate_limiter=limiter,
        sleeper=clock.sleep,
    )

    rules = adapter.get_market_rules(["BTC_USDT"])
    assert rules["BTC_USDT"].price_scale == 2
    assert rules["BTC_USDT"].min_amount == Decimal("1")
    assert calls["markets"] == 2
    assert clock.sleeps == [pytest.approx(4.0)]

    candles = adapter.get_candles("BTC_USDT", "HOUR_4", 10)
    assert len(candles) == 1
    assert candles[0].open == Decimal("99500.00")
    assert candles[0].close == Decimal("100500.00")

    ob = adapter.get_orderbook_top("BTC_USDT")
    assert ob.best_bid == Decimal("100499.50")
    assert ob.best_ask == Decimal("100500.50")
    assert seen_orderbook_limits == ["5"]

    with pytest.raises(ExchangeAPIError, match="Missing Poloniex API credentials"):
        adapter.get_balances()


def test_poloniex_non_429_4xx_fails_fast_without_retries() -> None:
    attempts = 0
    clock = _FakeClock()

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(403, text="forbidden")

    client = httpx.Client(base_url="https://api.poloniex.com", transport=httpx.MockTransport(handler))
    adapter = PoloniexSpotAdapter(
        _exchange_cfg(),
        http_client=client,
        rate_limiter=TokenBucketRateLimiter(5.0, 5, clock=clock, sleeper=clock.sleep),
        sleeper=clock.sleep,
    )

    with pytest.raises(ExchangeAPIError, match="client error 403"):
        adapter.get_market_rules(["BTC_USDT"])
    assert attempts == 1


def test_poloniex_currency_health_uses_trade_enable_and_delisted_flags() -> None:
    clock = _FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/currencies":
            return httpx.Response(
                200,
                json=[
                    {
                        "coin": "BTC",
                        "tradeEnable": True,
                        "delisted": False,
                        "networkList": [{"depositEnable": True, "withdrawalEnable": True}],
                    },
                    {
                        "coin": "ETH",
                        "tradeEnable": False,
                        "delisted": False,
                        "networkList": [{"depositEnable": True, "withdrawalEnable": False}],
                    },
                    {
                        "coin": "SOL",
                        "tradeEnable": True,
                        "delisted": True,
                        "networkList": [{"depositEnable": False, "withdrawalEnable": False}],
                    },
                ],
            )
        return httpx.Response(404)

    client = httpx.Client(base_url="https://api.poloniex.com", transport=httpx.MockTransport(handler))
    adapter = PoloniexSpotAdapter(
        _exchange_cfg(),
        http_client=client,
        rate_limiter=TokenBucketRateLimiter(5.0, 5, clock=clock, sleeper=clock.sleep),
        sleeper=clock.sleep,
    )
    health = adapter.get_currency_health(["BTC", "ETH", "SOL"])
    assert health["BTC"].trading_enabled is True
    assert health["BTC"].state == "NORMAL"
    assert health["ETH"].trading_enabled is False
    assert health["ETH"].state == "DISABLED"
    assert health["SOL"].trading_enabled is False
    assert health["SOL"].state == "DELISTED"

    # Missing tradeEnable must fail closed rather than defaulting to enabled.
    missing_client = httpx.Client(
        base_url="https://api.poloniex.com",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json=[{"coin": "BTC", "networkList": []}])
        ),
    )
    bad_adapter = PoloniexSpotAdapter(
        _exchange_cfg(),
        http_client=missing_client,
        rate_limiter=TokenBucketRateLimiter(5.0, 5, clock=clock, sleeper=clock.sleep),
        sleeper=clock.sleep,
    )
    with pytest.raises(ExchangeAPIError, match="tradeEnable"):
        bad_adapter.get_currency_health(["BTC"])


def test_poloniex_public_parsers_fail_fast_on_missing_fields() -> None:
    clock = _FakeClock()

    def _adapter_for(payload: object) -> PoloniexSpotAdapter:
        client = httpx.Client(
            base_url="https://api.poloniex.com",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
        )
        return PoloniexSpotAdapter(
            _exchange_cfg(),
            http_client=client,
            rate_limiter=TokenBucketRateLimiter(5.0, 5, clock=clock, sleeper=clock.sleep),
            sleeper=clock.sleep,
        )

    bad_markets = _adapter_for([{"symbol": "BTC_USDT", "symbolTradeLimit": {"priceScale": 2}}])
    with pytest.raises(ExchangeAPIError, match="quantityScale"):
        bad_markets.get_market_rules(["BTC_USDT"])

    bad_ob = _adapter_for({"bids": ["100", "1"], "asks": ["101", "1"]})
    with pytest.raises(ExchangeAPIError, match="timestamp"):
        bad_ob.get_orderbook_top("BTC_USDT")
