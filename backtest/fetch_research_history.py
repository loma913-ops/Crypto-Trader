"""Research-only multi-cycle historical OHLCV downloader (isolated from live execution)."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import shutil
import time
from typing import Any, Callable, Sequence

import httpx

from adapters.base import Candle
from adapters.poloniex import PoloniexSpotAdapter
from backtest.fetch_candles import candle_to_dict, count_candle_gaps
from config import POLONIEX_CANDLE_INTERVAL_SECONDS, AgentConfig, load_config
from ops.rate_limit import TokenBucketRateLimiter, compute_backoff_delay, parse_retry_after


BINANCE_INTERVAL_MAP: dict[str, str] = {
    "MINUTE_1": "1m",
    "MINUTE_5": "5m",
    "MINUTE_15": "15m",
    "MINUTE_30": "30m",
    "HOUR_1": "1h",
    "HOUR_2": "2h",
    "HOUR_4": "4h",
    "HOUR_6": "6h",
    "HOUR_12": "12h",
    "DAY_1": "1d",
    "DAY_3": "3d",
    "WEEK_1": "1w",
}


def parse_binance_kline(row: Sequence[Any]) -> Candle:
    """Parse one Binance spot kline row into a normalized Candle."""
    if len(row) < 8:
        raise ValueError(f"Unexpected Binance kline row length {len(row)}: {row!r}")
    return Candle(
        open_time_ms=int(row[0]),
        close_time_ms=int(row[6]),
        open=Decimal(str(row[1])),
        high=Decimal(str(row[2])),
        low=Decimal(str(row[3])),
        close=Decimal(str(row[4])),
        volume=Decimal(str(row[5])),
        quote_volume=Decimal(str(row[7])),
    )


def _fetch_klines_page(
    *,
    client: httpx.Client,
    limiter: TokenBucketRateLimiter,
    url: str,
    params: dict[str, Any],
    max_retries: int,
    retry_backoff_seconds: float,
    max_retry_delay_seconds: float,
    sleeper: Callable[[float], None],
) -> list[list[Any]]:
    for attempt in range(max_retries + 1):
        limiter.acquire()
        try:
            resp = client.get(url, params=params)
        except httpx.RequestError as exc:
            if attempt >= max_retries:
                raise RuntimeError(f"Research history request failed: {exc}") from exc
            delay = compute_backoff_delay(
                attempt, retry_backoff_seconds, max_retry_delay_seconds
            )
            sleeper(delay)
            continue

        if resp.status_code == 200:
            payload = resp.json()
            if not isinstance(payload, list):
                raise RuntimeError(f"Expected JSON list from klines endpoint, got {type(payload).__name__}")
            return payload

        if resp.status_code in (418, 429, 500, 502, 503, 504) and attempt < max_retries:
            retry_after = parse_retry_after(resp.headers.get("Retry-After"))
            if retry_after is not None:
                limiter.penalize(retry_after)
            delay = compute_backoff_delay(
                attempt,
                retry_backoff_seconds,
                max_retry_delay_seconds,
                retry_after_seconds=retry_after,
            )
            sleeper(delay)
            continue

        raise RuntimeError(
            f"Research history HTTP {resp.status_code} from {url}: {resp.text[:250]}"
        )

    raise RuntimeError(f"Exhausted retries fetching research history from {url}")


def fetch_research_symbol_history(
    *,
    client: httpx.Client,
    limiter: TokenBucketRateLimiter,
    base_url: str,
    remote_symbol: str,
    interval: str,
    interval_seconds: int,
    candles_per_page: int,
    start_time_ms: int,
    end_time_ms: int,
    max_retries: int,
    retry_backoff_seconds: float,
    max_retry_delay_seconds: float,
    sleeper: Callable[[float], None] = time.sleep,
) -> list[Candle]:
    """Fetch paginated closed klines for a research symbol in [start_time_ms, end_time_ms]."""
    if interval not in BINANCE_INTERVAL_MAP:
        raise ValueError(
            f"Unsupported research interval {interval!r}; supported: {sorted(BINANCE_INTERVAL_MAP)}"
        )
    remote_interval = BINANCE_INTERVAL_MAP[interval]
    url = f"{base_url.rstrip('/')}/api/v3/klines"
    step_ms = interval_seconds * 1000
    by_open: dict[int, Candle] = {}

    cursor_ms = start_time_ms
    while cursor_ms < end_time_ms:
        rows = _fetch_klines_page(
            client=client,
            limiter=limiter,
            url=url,
            params={
                "symbol": remote_symbol,
                "interval": remote_interval,
                "startTime": cursor_ms,
                "endTime": end_time_ms,
                "limit": candles_per_page,
            },
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
            max_retry_delay_seconds=max_retry_delay_seconds,
            sleeper=sleeper,
        )
        if not rows:
            break

        batch = [parse_binance_kline(r) for r in rows]
        for candle in batch:
            if candle.close_time_ms <= end_time_ms:
                by_open[candle.open_time_ms] = candle

        next_cursor = batch[-1].open_time_ms + step_ms
        if next_cursor <= cursor_ms:
            break
        cursor_ms = next_cursor

    return [by_open[k] for k in sorted(by_open)]


def ensure_market_rules_parity(cfg: AgentConfig, out_dir: Path) -> Path:
    """Copy Poloniex market_rules.json from primary cache or fetch live rules for sizing parity."""
    target_rules = out_dir / "market_rules.json"
    source_rules = Path(cfg.backtest.candles_dir) / "market_rules.json"
    if source_rules.is_file():
        shutil.copy2(source_rules, target_rules)
        return target_rules

    with PoloniexSpotAdapter(cfg.exchange) as adapter:
        rules = adapter.get_market_rules(cfg.exchange.watchlist)
        rules_payload = {sym: asdict(r) for sym, r in rules.items()}
        for sym_data in rules_payload.values():
            sym_data["min_amount"] = str(sym_data["min_amount"])
            sym_data["min_quantity"] = str(sym_data["min_quantity"])
        target_rules.write_text(json.dumps(rules_payload, indent=2), encoding="utf-8")
    return target_rules


def download_research_history(
    cfg: AgentConfig | None = None,
    *,
    force: bool = False,
    http_client: httpx.Client | None = None,
    now_ms_fn: Callable[[], int] | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> Path:
    """Download multi-cycle research OHLCV candles into the isolated research cache directory."""
    config = cfg or load_config()
    rh = config.backtest.research_history
    if not rh.enabled and not force:
        raise RuntimeError(
            "backtest.research_history.enabled is false in config/agent_config.toml. "
            "Enable it or pass --force to download research history."
        )

    out_dir = Path(rh.candles_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ensure_market_rules_parity(config, out_dir)

    start_dt = datetime.fromisoformat(rh.start_date_utc).replace(tzinfo=timezone.utc)
    start_ms = int(start_dt.timestamp() * 1000)
    now_ms = now_ms_fn() if now_ms_fn is not None else int(time.time() * 1000)

    limiter = TokenBucketRateLimiter(
        rh.rate_limit_requests_per_second,
        rh.rate_limit_burst,
        sleeper=sleeper,
    )

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=float(rh.request_timeout_seconds))
    try:
        for interval in rh.intervals:
            step_sec = POLONIEX_CANDLE_INTERVAL_SECONDS[interval]
            step_ms = step_sec * 1000
            last_closed_ms = (now_ms // step_ms) * step_ms
            for symbol in config.exchange.watchlist:
                remote_sym = rh.symbol_map[symbol]
                candles = fetch_research_symbol_history(
                    client=client,
                    limiter=limiter,
                    base_url=rh.base_url,
                    remote_symbol=remote_sym,
                    interval=interval,
                    interval_seconds=step_sec,
                    candles_per_page=rh.candles_per_page,
                    start_time_ms=start_ms,
                    end_time_ms=last_closed_ms,
                    max_retries=rh.max_retries,
                    retry_backoff_seconds=rh.retry_backoff_seconds,
                    max_retry_delay_seconds=rh.max_retry_delay_seconds,
                    sleeper=sleeper,
                )
                gap_count = count_candle_gaps(candles, step_sec)
                out_path = out_dir / f"{symbol}_{interval}.json"
                out_path.write_text(
                    json.dumps([candle_to_dict(c) for c in candles]),
                    encoding="utf-8",
                )
                inception = (
                    datetime.fromtimestamp(candles[0].open_time_ms / 1000, tz=timezone.utc).strftime(
                        "%Y-%m-%d"
                    )
                    if candles
                    else "N/A"
                )
                print(
                    f"Saved {len(candles)} {interval} research candles for {symbol} ({remote_sym}, "
                    f"inception={inception}, gaps={gap_count}) -> {out_path}"
                )
    finally:
        if owns_client:
            client.close()

    return out_dir


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download optional research-only multi-cycle OHLCV candles."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run even when backtest.research_history.enabled is false.",
    )
    args = parser.parse_args()
    download_research_history(force=args.force)


if __name__ == "__main__":
    main()
