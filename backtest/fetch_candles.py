"""Kraken Pro market-rules and OHLCV candle downloader (via /0/public/Trades aggregation or /0/public/OHLC)."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import time
from typing import Any, Callable, Sequence

from adapters.base import Candle, MarketRules, TradeTick
from adapters.kraken import KrakenSpotAdapter
from config import (
    KRAKEN_CANDLE_INTERVAL_SECONDS,
    REGISTERED_STRATEGIES,
    AgentConfig,
    load_config,
)
from core.strategies.registry import build_strategy


_CHECKPOINT_PAGE_INTERVAL = 50


def candle_to_dict(c: Candle) -> dict[str, object]:
    """Serialize a Candle into the canonical JSON-compatible cache dictionary."""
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


_candle_to_dict = candle_to_dict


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


class CandleAccumulator:
    """Streaming OHLCV bucket aggregator from ascending trade ticks."""

    def __init__(
        self,
        interval_seconds: int,
        start_time_ms: int,
        end_time_ms: int,
        buckets: dict[int, list[Decimal]] | None = None,
    ) -> None:
        self.interval_seconds = interval_seconds
        self.step_ms = interval_seconds * 1000
        self.start_time_ms = start_time_ms
        self.end_time_ms = end_time_ms
        self._buckets: dict[int, list[Decimal]] = buckets if buckets is not None else {}

    def add_tick(self, tick: TradeTick) -> None:
        """Fold a single trade tick into its aligned UTC candle bucket."""
        if tick.time_ms < self.start_time_ms or tick.time_ms >= self.end_time_ms:
            return
        open_ms = (tick.time_ms // self.step_ms) * self.step_ms
        quote_vol = tick.price * tick.volume
        existing = self._buckets.get(open_ms)
        if existing is None:
            self._buckets[open_ms] = [
                tick.price,
                tick.price,
                tick.price,
                tick.price,
                tick.volume,
                quote_vol,
            ]
        else:
            if tick.price > existing[1]:
                existing[1] = tick.price
            if tick.price < existing[2]:
                existing[2] = tick.price
            existing[3] = tick.price
            existing[4] += tick.volume
            existing[5] += quote_vol

    def to_candles(self, *, forward_fill: bool = True) -> list[Candle]:
        """Materialize sorted closed Candle objects, optionally forward-filling zero-trade bars."""
        candles: list[Candle] = []
        for open_ms in sorted(self._buckets):
            o, h, low, c, vol, qvol = self._buckets[open_ms]
            candles.append(
                Candle(
                    open_time_ms=open_ms,
                    close_time_ms=open_ms + self.step_ms - 1,
                    open=o,
                    high=h,
                    low=low,
                    close=c,
                    volume=vol,
                    quote_volume=qvol,
                )
            )
        if not forward_fill:
            return candles
        return forward_fill_candles(candles, self.interval_seconds, end_time_ms=self.end_time_ms)

    def serialize_buckets(self) -> dict[str, list[str]]:
        """Serialize buckets to JSON-safe strings for resumable checkpoints."""
        return {str(k): [str(v) for v in vals] for k, vals in self._buckets.items()}

    @classmethod
    def from_serialized_buckets(
        cls,
        interval_seconds: int,
        start_time_ms: int,
        end_time_ms: int,
        raw_buckets: dict[str, list[str]],
    ) -> CandleAccumulator:
        """Restore a CandleAccumulator from serialized checkpoint buckets."""
        parsed = {int(k): [Decimal(x) for x in vals] for k, vals in raw_buckets.items()}
        return cls(interval_seconds, start_time_ms, end_time_ms, buckets=parsed)


def forward_fill_candles(
    candles: Sequence[Candle],
    interval_seconds: int,
    *,
    end_time_ms: int | None = None,
) -> list[Candle]:
    """Forward-fill zero-trade intervals from the first observed bar to end_time_ms."""
    if not candles:
        return []
    step_ms = interval_seconds * 1000
    by_open: dict[int, Candle] = {c.open_time_ms: c for c in candles}
    sorted_opens = sorted(by_open)
    first_open = sorted_opens[0]
    last_open = sorted_opens[-1]
    if end_time_ms is not None and (end_time_ms - step_ms) >= first_open:
        target_open = ((end_time_ms - step_ms) // step_ms) * step_ms
        if target_open > last_open:
            last_open = target_open

    filled: list[Candle] = []
    prev_close = by_open[first_open].close
    cursor = first_open
    while cursor <= last_open:
        existing = by_open.get(cursor)
        if existing is not None:
            filled.append(existing)
            prev_close = existing.close
        else:
            filled.append(
                Candle(
                    open_time_ms=cursor,
                    close_time_ms=cursor + step_ms - 1,
                    open=prev_close,
                    high=prev_close,
                    low=prev_close,
                    close=prev_close,
                    volume=Decimal("0"),
                    quote_volume=Decimal("0"),
                )
            )
        cursor += step_ms
    return filled


def aggregate_trades_to_candles(
    ticks: Sequence[TradeTick],
    interval_seconds: int,
    start_time_ms: int,
    end_time_ms: int,
    *,
    forward_fill: bool = True,
) -> list[Candle]:
    """Aggregate ascending TradeTick records into closed OHLCV Candles."""
    acc = CandleAccumulator(interval_seconds, start_time_ms, end_time_ms)
    for tick in ticks:
        acc.add_tick(tick)
    return acc.to_candles(forward_fill=forward_fill)


def fetch_symbol_history_from_trades(
    adapter: KrakenSpotAdapter,
    symbol: str,
    interval_windows: dict[str, tuple[int, int, int]],
    *,
    checkpoint_path: Path | None = None,
    checkpoint_every_pages: int = _CHECKPOINT_PAGE_INTERVAL,
) -> dict[str, list[Candle]]:
    """Aggregate multi-interval OHLCV candles in a single forward pass over /0/public/Trades."""
    if not interval_windows:
        return {}

    min_start_ms = min(w[1] for w in interval_windows.values())
    max_end_ms = max(w[2] for w in interval_windows.values())
    cursor_ns = str(min_start_ms * 1_000_000)

    accumulators: dict[str, CandleAccumulator] = {
        iv: CandleAccumulator(step_sec, iv_start, iv_end)
        for iv, (step_sec, iv_start, iv_end) in interval_windows.items()
    }

    if checkpoint_path is not None and checkpoint_path.is_file():
        ckpt = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        cursor_ns = str(ckpt["cursor_ns"])
        raw_intervals = ckpt.get("intervals") or {}
        for iv, (step_sec, iv_start, iv_end) in interval_windows.items():
            if iv in raw_intervals:
                accumulators[iv] = CandleAccumulator.from_serialized_buckets(
                    step_sec, iv_start, iv_end, raw_intervals[iv]
                )
        print(f"Resuming {symbol} trades download from checkpoint cursor={cursor_ns}", flush=True)
    else:
        start_iso = datetime.fromtimestamp(min_start_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        end_iso = datetime.fromtimestamp(max_end_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        print(f"[{symbol}] Downloading /0/public/Trades from {start_iso} to {end_iso}...", flush=True)

    total_span_ms = max(1, max_end_ms - min_start_ms)
    pages = 0
    total_trades = 0
    while True:
        ticks, next_ns = adapter.get_trades_page(symbol, since_ns=cursor_ns)
        if not ticks:
            break
        for tick in ticks:
            if tick.time_ms >= max_end_ms:
                continue
            for acc in accumulators.values():
                acc.add_tick(tick)

        pages += 1
        total_trades += len(ticks)
        reached_end = next_ns == cursor_ns or ticks[-1].time_ms >= max_end_ms
        cursor_ns = next_ns

        if pages == 1 or pages % 10 == 0 or reached_end:
            last_ms = min(ticks[-1].time_ms, max_end_ms)
            pct = max(0.0, min(100.0, ((last_ms - min_start_ms) / total_span_ms) * 100.0))
            last_iso = datetime.fromtimestamp(last_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            print(
                f"[{symbol}] page {pages} ({total_trades:,} trades) | reached {last_iso} ({pct:.1f}%)",
                flush=True,
            )

        if checkpoint_path is not None and not reached_end and (pages % checkpoint_every_pages == 0):
            checkpoint_payload = {
                "symbol": symbol,
                "cursor_ns": cursor_ns,
                "intervals": {iv: acc.serialize_buckets() for iv, acc in accumulators.items()},
            }
            checkpoint_path.write_text(json.dumps(checkpoint_payload), encoding="utf-8")

        if reached_end:
            break

    if checkpoint_path is not None and checkpoint_path.is_file():
        checkpoint_path.unlink()

    return {iv: acc.to_candles() for iv, acc in accumulators.items()}


def fetch_symbol_history_ohlc(
    adapter: KrakenSpotAdapter,
    symbol: str,
    interval: str,
    interval_seconds: int,
    candles_per_page: int,
    start_time_ms: int,
    end_time_ms: int,
) -> list[Candle]:
    """Fetch up to the latest 720 closed candles directly from /0/public/OHLC."""
    batch = adapter.get_candles(
        symbol=symbol,
        interval=interval,
        limit=candles_per_page,
        start_time_ms=start_time_ms,
        end_time_ms=end_time_ms,
    )
    return [c for c in batch if c.close_time_ms <= end_time_ms]


def count_candle_gaps(candles: list[Candle], interval_seconds: int) -> int:
    """Count timestamp gaps where consecutive candles exceed one interval."""
    step_ms = interval_seconds * 1000
    gaps = 0
    for idx in range(1, len(candles)):
        if (candles[idx].open_time_ms - candles[idx - 1].open_time_ms) != step_ms:
            gaps += 1
    return gaps


def download_all(
    cfg: AgentConfig | None = None,
    *,
    include_matrix: bool = False,
    ohlc_only: bool = False,
    full_refresh: bool = False,
    now_ms_fn: Callable[[], int] | None = None,
    adapter_factory: Callable[[ExchangeConfig], KrakenSpotAdapter] | None = None,
) -> Path:
    """Download Kraken Pro market rules and OHLCV candles into the local cache."""
    config = cfg or load_config()
    out_dir = Path(config.backtest.candles_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    now_ms = now_ms_fn() if now_ms_fn is not None else int(time.time() * 1000)
    step_ms = config.exchange.candle_interval_seconds * 1000
    last_closed_ms = (now_ms // step_ms) * step_ms
    start_ms = last_closed_ms - (config.backtest.history_days * 86_400 * 1000)
    max_warmup = max(
        build_strategy(config.strategy, name).warmup_bars
        for name in REGISTERED_STRATEGIES
    )

    requested_intervals: list[str] = [config.exchange.candle_interval]
    if config.strategy.mtf.enabled:
        requested_intervals.append(config.strategy.mtf.regime_interval)
    if include_matrix:
        for preset in config.comparison.timeframe_matrix:
            requested_intervals.append(preset.candle_interval)
            if preset.mtf_enabled:
                requested_intervals.append(preset.regime_interval)
    unique_intervals = list(dict.fromkeys(requested_intervals))

    interval_windows: dict[str, tuple[int, int, int]] = {}
    for iv in unique_intervals:
        iv_step_sec = KRAKEN_CANDLE_INTERVAL_SECONDS[iv]
        iv_step_ms = iv_step_sec * 1000
        iv_last_closed_ms = (now_ms // iv_step_ms) * iv_step_ms
        if iv == config.exchange.candle_interval:
            iv_start_ms = start_ms
        else:
            iv_start_ms = start_ms - (max_warmup * iv_step_ms)
        interval_windows[iv] = (iv_step_sec, iv_start_ms, iv_last_closed_ms)

    factory = adapter_factory or (lambda ex_cfg: KrakenSpotAdapter(ex_cfg))
    with factory(config.exchange) as adapter:
        rules = adapter.get_market_rules(config.exchange.watchlist)
        rules_payload = {sym: asdict(r) for sym, r in rules.items()}
        for sym_data in rules_payload.values():
            sym_data["min_amount"] = str(sym_data["min_amount"])
            sym_data["min_quantity"] = str(sym_data["min_quantity"])

        rules_path = out_dir / "market_rules.json"
        rules_path.write_text(json.dumps(rules_payload, indent=2), encoding="utf-8")

        for symbol in config.exchange.watchlist:
            if ohlc_only:
                by_interval = {
                    iv: fetch_symbol_history_ohlc(
                        adapter=adapter,
                        symbol=symbol,
                        interval=iv,
                        interval_seconds=iv_step_sec,
                        candles_per_page=config.exchange.candles_per_page,
                        start_time_ms=iv_start_ms,
                        end_time_ms=iv_end_ms,
                    )
                    for iv, (iv_step_sec, iv_start_ms, iv_end_ms) in interval_windows.items()
                }
            else:
                ckpt_path = out_dir / f".{symbol}_trades_checkpoint.json"
                can_incremental = (
                    not full_refresh
                    and not ckpt_path.is_file()
                    and all((out_dir / f"{symbol}_{iv}.json").is_file() for iv in unique_intervals)
                )
                existing_by_iv: dict[str, list[Candle]] = {}
                if can_incremental:
                    existing_by_iv = {
                        iv: load_cached_candles(out_dir, symbol, iv) for iv in unique_intervals
                    }
                    if not all(existing_by_iv.values()):
                        can_incremental = False

                if can_incremental:
                    incremental_windows = {
                        iv: (iv_step_sec, existing_by_iv[iv][-1].open_time_ms, iv_end_ms)
                        for iv, (iv_step_sec, _, iv_end_ms) in interval_windows.items()
                    }
                    new_by_iv = (
                        fetch_symbol_history_from_trades(
                            adapter=adapter,
                            symbol=symbol,
                            interval_windows=incremental_windows,
                            checkpoint_path=ckpt_path,
                        )
                        if any(s < e for _, s, e in incremental_windows.values())
                        else {iv: [] for iv in unique_intervals}
                    )
                    by_interval = {}
                    for iv, (iv_step_sec, overlap_start_ms, iv_end_ms) in incremental_windows.items():
                        prefix = [c for c in existing_by_iv[iv] if c.open_time_ms < overlap_start_ms]
                        merged = prefix + new_by_iv.get(iv, [])
                        by_interval[iv] = forward_fill_candles(
                            merged, iv_step_sec, end_time_ms=iv_end_ms
                        )
                else:
                    by_interval = fetch_symbol_history_from_trades(
                        adapter=adapter,
                        symbol=symbol,
                        interval_windows=interval_windows,
                        checkpoint_path=ckpt_path,
                    )

            for iv, candles in by_interval.items():
                iv_step_sec = KRAKEN_CANDLE_INTERVAL_SECONDS[iv]
                gap_count = count_candle_gaps(candles, iv_step_sec)
                candle_path = out_dir / f"{symbol}_{iv}.json"
                candle_path.write_text(
                    json.dumps([candle_to_dict(c) for c in candles]),
                    encoding="utf-8",
                )
                print(
                    f"Saved {len(candles)} {iv} candles "
                    f"(gaps={gap_count}) for {symbol} -> {candle_path}"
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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download Kraken Pro market rules and OHLCV candles for Stage 1 backtesting."
    )
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="Also download all intervals defined in comparison.timeframe_matrix.",
    )
    parser.add_argument(
        "--ohlc-only",
        action="store_true",
        help="Use /0/public/OHLC (fast, max 720 recent bars) instead of full /0/public/Trades aggregation.",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Force a full /0/public/Trades re-download instead of incremental cache update.",
    )
    args = parser.parse_args()
    download_all(include_matrix=args.matrix, ohlc_only=args.ohlc_only, full_refresh=args.full)


if __name__ == "__main__":
    main()
