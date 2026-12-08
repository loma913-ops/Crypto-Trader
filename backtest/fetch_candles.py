"""Paginated Poloniex OHLCV candle and market-rules downloader."""

from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path
import time
from typing import Any

from adapters.base import Candle, MarketRules
from adapters.poloniex import PoloniexSpotAdapter
from config import REGISTERED_STRATEGIES, AgentConfig, load_config
from core.strategies.registry import build_strategy


def _candle_to_dict(c: Candle) -> dict[str, object]:
    return {
        "open_time_ms": c.open_time_ms,
        "close_time_ms": c.close_time_ms,
        "open": str(c.open),
        "high": str(c.high),
        "low": str(c.low),
        "close": str(c.close),
        "volume": str(c.volume),
        "quote_volume": str(c.quote_volume),
    }


def _dict_to_candle(d: dict[str, Any]) -> Candle:
    return Candle(
        open_time_ms=int(d["open_time_ms"]),
        close_time_ms=int(d["close_time_ms"]),
        open=Decimal(str(d["open"])),
        high=Decimal(str(d["high"])),
        low=Decimal(str(d["low"])),
        close=Decimal(str(d["close"])),
        volume=Decimal(str(d["volume"])),
        quote_volume=Decimal(str(d["quote_volume"])),
    )


def fetch_symbol_history(
    adapter: PoloniexSpotAdapter,
    symbol: str,
    interval: str,
    interval_seconds: int,
    candles_per_page: int,
    start_time_ms: int,
    end_time_ms: int,
) -> list[Candle]:
    """Fetch paginated closed candles for a symbol in [start_time_ms, end_time_ms]."""
    step_ms = interval_seconds * 1000
    window_ms = candles_per_page * step_ms
    by_open: dict[int, Candle] = {}

    cursor_ms = start_time_ms
    while cursor_ms < end_time_ms:
        page_end_ms = min(end_time_ms, cursor_ms + window_ms)
        batch = adapter.get_candles(
            symbol=symbol,
            interval=interval,
            limit=candles_per_page,
            start_time_ms=cursor_ms,
            end_time_ms=page_end_ms,
        )
        for candle in batch:
            if candle.close_time_ms <= end_time_ms:
                by_open[candle.open_time_ms] = candle
        if page_end_ms >= end_time_ms:
            break
        # Advance to page_end_ms (deduplicated by open_time_ms) so zero bars are skipped
        cursor_ms = page_end_ms

    return [by_open[k] for k in sorted(by_open)]


def count_candle_gaps(candles: list[Candle], interval_seconds: int) -> int:
    """Count timestamp gaps where consecutive candles exceed one interval."""
    step_ms = interval_seconds * 1000
    gaps = 0
    for idx in range(1, len(candles)):
        if (candles[idx].open_time_ms - candles[idx - 1].open_time_ms) != step_ms:
            gaps += 1
    return gaps


def download_all(cfg: AgentConfig | None = None) -> Path:
    """Download market rules and configured history of candles into the local cache."""
    config = cfg or load_config()
    out_dir = Path(config.backtest.candles_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    now_ms = int(time.time() * 1000)
    step_ms = config.exchange.candle_interval_seconds * 1000
    last_closed_ms = (now_ms // step_ms) * step_ms
    start_ms = last_closed_ms - (config.backtest.history_days * 86_400 * 1000)

    with PoloniexSpotAdapter(config.exchange) as adapter:
        rules = adapter.get_market_rules(config.exchange.watchlist)
        rules_payload = {sym: asdict(r) for sym, r in rules.items()}
        for sym_data in rules_payload.values():
            sym_data["min_amount"] = str(sym_data["min_amount"])
            sym_data["min_quantity"] = str(sym_data["min_quantity"])

        rules_path = out_dir / "market_rules.json"
        rules_path.write_text(json.dumps(rules_payload, indent=2), encoding="utf-8")

        for symbol in config.exchange.watchlist:
            candles = fetch_symbol_history(
                adapter=adapter,
                symbol=symbol,
                interval=config.exchange.candle_interval,
                interval_seconds=config.exchange.candle_interval_seconds,
                candles_per_page=config.exchange.candles_per_page,
                start_time_ms=start_ms,
                end_time_ms=last_closed_ms,
            )
            gap_count = count_candle_gaps(candles, config.exchange.candle_interval_seconds)
            candle_path = out_dir / f"{symbol}_{config.exchange.candle_interval}.json"
            candle_path.write_text(
                json.dumps([_candle_to_dict(c) for c in candles]),
                encoding="utf-8",
            )
            print(f"Saved {len(candles)} candles (gaps={gap_count}) for {symbol} -> {candle_path}")

        if config.strategy.mtf.enabled:
            max_warmup = max(
                build_strategy(config.strategy, name).warmup_bars
                for name in REGISTERED_STRATEGIES
            )
            regime_interval = config.strategy.mtf.regime_interval
            regime_step_sec = config.strategy.mtf.regime_interval_seconds
            regime_step_ms = regime_step_sec * 1000
            regime_last_closed_ms = (now_ms // regime_step_ms) * regime_step_ms
            regime_start_ms = start_ms - (max_warmup * regime_step_ms)

            for symbol in config.exchange.watchlist:
                regime_candles = fetch_symbol_history(
                    adapter=adapter,
                    symbol=symbol,
                    interval=regime_interval,
                    interval_seconds=regime_step_sec,
                    candles_per_page=config.exchange.candles_per_page,
                    start_time_ms=regime_start_ms,
                    end_time_ms=regime_last_closed_ms,
                )
                regime_gap_count = count_candle_gaps(regime_candles, regime_step_sec)
                regime_path = out_dir / f"{symbol}_{regime_interval}.json"
                regime_path.write_text(
                    json.dumps([_candle_to_dict(c) for c in regime_candles]),
                    encoding="utf-8",
                )
                print(
                    f"Saved {len(regime_candles)} {regime_interval} candles "
                    f"(gaps={regime_gap_count}) for {symbol} -> {regime_path}"
                )

    return out_dir


def load_cached_market_rules(candles_dir: str | Path) -> dict[str, MarketRules]:
    """Load cached MarketRules from disk."""
    path = Path(candles_dir) / "market_rules.json"
    if not path.is_file():
        raise FileNotFoundError(f"Cached market rules not found: {path}. Run fetch_candles first.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        sym: MarketRules(
            symbol=str(d["symbol"]),
            base_asset=str(d["base_asset"]),
            quote_asset=str(d["quote_asset"]),
            price_scale=int(d["price_scale"]),
            quantity_scale=int(d["quantity_scale"]),
            min_amount=Decimal(str(d["min_amount"])),
            min_quantity=Decimal(str(d["min_quantity"])),
            state=str(d["state"]),
        )
        for sym, d in raw.items()
    }


def load_cached_candles(
    candles_dir: str | Path,
    symbol: str,
    interval: str,
) -> list[Candle]:
    """Load cached OHLCV candles for a symbol from disk."""
    path = Path(candles_dir) / f"{symbol}_{interval}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Cached candles not found: {path}. Run fetch_candles first.")
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [_dict_to_candle(item) for item in raw]


if __name__ == "__main__":
    download_all()
