"""Unit tests for optional research-only multi-cycle historical OHLCV importer."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
import json
from pathlib import Path

import httpx
import pytest

from backtest.fetch_candles import load_cached_candles, load_cached_market_rules
from backtest.fetch_research_history import (
    download_research_history,
    fetch_research_symbol_history,
    parse_binance_kline,
)
from config import load_config
from ops.rate_limit import TokenBucketRateLimiter


def _kline_row(open_ms: int, close_ms: int, close_px: str) -> list[object]:
    return [
        open_ms,
        "100.0",
        "105.0",
        "98.0",
        close_px,
        "12.5",
        close_ms,
        "1250.0",
        10,
        "6.0",
        "600.0",
        "0",
    ]


def test_parse_binance_kline_and_paginated_fetch_with_429_retry() -> None:
    c = parse_binance_kline(_kline_row(0, 3_599_999, "101.5"))
    assert c.open_time_ms == 0
    assert c.close_time_ms == 3_599_999
    assert c.close == Decimal("101.5")

    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        assert request.url.path == "/api/v3/klines"
        start_time = int(request.url.params["startTime"])
        if calls["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
        if start_time == 0:
            # Page 1 includes bars 0 and 1 (with bar 1 repeated on page 2 to verify deduplication)
            return httpx.Response(
                200,
                json=[
                    _kline_row(0, 3_599_999, "101"),
                    _kline_row(3_600_000, 7_199_999, "102"),
                ],
            )
        if start_time == 7_200_000:
            # Page 2 includes bar 2 plus an unclosed bar 3 (close_time > end_time_ms=10_800_000)
            return httpx.Response(
                200,
                json=[
                    _kline_row(7_200_000, 10_799_999, "103"),
                    _kline_row(10_800_000, 14_399_999, "999"),
                ],
            )
        return httpx.Response(200, json=[])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    limiter = TokenBucketRateLimiter(100.0, 10, sleeper=lambda _: None)
    candles = fetch_research_symbol_history(
        client=client,
        limiter=limiter,
        base_url="https://data-api.binance.vision",
        remote_symbol="BTCUSDT",
        interval="HOUR_1",
        interval_seconds=3600,
        candles_per_page=2,
        start_time_ms=0,
        end_time_ms=10_800_000,
        max_retries=2,
        retry_backoff_seconds=0.0,
        max_retry_delay_seconds=0.0,
        sleeper=lambda _: None,
    )
    client.close()

    assert [x.open_time_ms for x in candles] == [0, 3_600_000, 7_200_000]
    assert [x.close for x in candles] == [Decimal("101"), Decimal("102"), Decimal("103")]


def test_download_research_history_writes_schema_compatible_cache_and_rules(tmp_path: Path) -> None:
    cfg = load_config()
    primary_dir = tmp_path / "primary_candles"
    research_dir = tmp_path / "research_candles"
    primary_dir.mkdir(parents=True)
    (primary_dir / "market_rules.json").write_text(
        json.dumps(
            {
                "BTC_USDT": {
                    "symbol": "BTC_USDT",
                    "base_asset": "BTC",
                    "quote_asset": "USDT",
                    "price_scale": 2,
                    "quantity_scale": 6,
                    "min_amount": "1",
                    "min_quantity": "0.00001",
                    "state": "NORMAL",
                }
            }
        ),
        encoding="utf-8",
    )

    test_cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        backtest=replace(
            cfg.backtest,
            candles_dir=str(primary_dir),
            research_history=replace(
                cfg.backtest.research_history,
                enabled=True,
                candles_dir=str(research_dir),
                start_date_utc="2026-01-01",
                intervals=("DAY_1",),
            ),
        ),
    )

    day0_ms = 1_767_225_600_000  # 2026-01-01T00:00:00Z

    def handler(request: httpx.Request) -> httpx.Response:
        if int(request.url.params["startTime"]) == day0_ms:
            return httpx.Response(
                200,
                json=[_kline_row(day0_ms, day0_ms + 86_399_999, "95000")],
            )
        return httpx.Response(200, json=[])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    out = download_research_history(
        test_cfg,
        http_client=client,
        now_ms_fn=lambda: day0_ms + 86_400_000,
        sleeper=lambda _: None,
    )
    client.close()

    assert out == research_dir
    loaded_rules = load_cached_market_rules(research_dir)
    assert loaded_rules["BTC_USDT"].min_amount == Decimal("1")
    loaded_candles = load_cached_candles(research_dir, "BTC_USDT", "DAY_1")
    assert len(loaded_candles) == 1
    assert loaded_candles[0].close == Decimal("95000")

    disabled_cfg = replace(
        test_cfg,
        backtest=replace(
            test_cfg.backtest,
            research_history=replace(test_cfg.backtest.research_history, enabled=False),
        ),
    )
    with pytest.raises(RuntimeError, match="enabled is false"):
        download_research_history(disabled_cfg)
