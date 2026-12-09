"""Deterministic Stage 1 backtest (strict next-bar-open execution), blind walk-forward, and forensic report."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
import math
from pathlib import Path
import random
from typing import Any, Sequence

from backtest.fetch_candles import (
    count_candle_gaps,
    load_cached_candles,
    load_cached_market_rules,
)
from adapters.base import Candle, MarketRules
from config import AgentConfig, load_config
from core.risk import (
    adjust_free_quote_for_entry_fee,
    calculate_position_size,
    compute_open_position_risk_usdc,
    evaluate_circuit_breakers,
    floor_to_scale,
)
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    TradingStrategy,
    rank_entry_candidates,
)
from core.strategies.mtf import (
    build_regime_index_map,
    evaluate_mtf_entry,
    evaluate_mtf_open,
    is_leader_regime_allowed,
)
from core.strategies.registry import build_strategy


@dataclass
class _SimPosition:
    symbol: str
    qty: Decimal
    entry_price: Decimal
    entry_fee_usdc: Decimal
    stop_price: Decimal
    entry_bar: int
    entry_time_ms: int
    initial_stop_price: Decimal
    peak_price: Decimal


@dataclass(frozen=True)
class SimulatedTrade:
    """Completed round-trip simulated trade."""

    symbol: str
    qty: Decimal
    entry_price: Decimal
    exit_price: Decimal
    net_pnl_usdc: Decimal
    return_pct: Decimal
    exit_reason: str
    bars_held: int
    entry_time_ms: int
    exit_time_ms: int
    entry_fee_usdc: Decimal
    exit_fee_usdc: Decimal


@dataclass(frozen=True)
class OpenSimulatedPosition:
    """Position still open at the end of the simulation window."""

    symbol: str
    qty: Decimal
    entry_time_ms: int
    entry_price: Decimal
    entry_fee_usdc: Decimal
    current_stop_price: Decimal
    mark_price: Decimal
    bars_held: int


@dataclass(frozen=True)
class BuyAndHoldBenchmark:
    """Equal-weight buy-and-hold benchmark over the exact aligned evaluation window."""

    basket_return_pct: Decimal
    basket_max_drawdown_pct: Decimal
    per_symbol_return_pct: dict[str, Decimal]
    per_symbol_max_drawdown_pct: dict[str, Decimal]


@dataclass(frozen=True)
class BacktestSummary:
    """Aggregate performance, sizing, outlier, and circuit-breaker diagnostics."""

    strategy_name: str
    initial_capital_usdc: Decimal
    final_equity_usdc: Decimal
    total_return_pct: Decimal
    cagr_pct: Decimal
    max_drawdown_pct: Decimal
    calmar_ratio: Decimal
    trade_count: int
    win_rate_pct: Decimal
    profit_factor: Decimal
    expectancy_usdc: Decimal
    closed_pnl_usdc: Decimal
    top3_trades_pnl_usdc: Decimal
    pnl_excl_top3_usdc: Decimal
    daily_halt_breaches: int
    drawdown_halt_breaches: int
    open_positions_at_end: int
    candle_gaps_detected: int
    skipped_min_notional: dict[str, int]
    skipped_insufficient_reserve: int
    trades_by_symbol: dict[str, int]
    bars_evaluated: int
    skipped_risk_cap: int = 0
    trades: tuple[SimulatedTrade, ...] = ()
    open_positions: tuple[OpenSimulatedPosition, ...] = ()
    sharpe_ratio: Decimal = Decimal("0")
    bootstrap_p_value: Decimal | None = None


@dataclass(frozen=True)
class RegimeSegmentResult:
    """Performance of a strategy and BTC/leader benchmark within one chronological regime segment."""

    segment_index: int
    start_dt: str
    end_dt: str
    regime: str
    benchmark_symbol: str
    benchmark_return_pct: Decimal
    strategy_return_pct: Decimal
    max_drawdown_pct: Decimal
    sharpe_ratio: Decimal
    trade_count: int
    profit_factor: Decimal


@dataclass(frozen=True)
class RegimeAggregate:
    """Aggregated performance across all segments of a given regime label."""

    regime: str
    segment_count: int
    avg_strategy_return_pct: Decimal
    avg_benchmark_return_pct: Decimal
    worst_max_drawdown_pct: Decimal
    avg_sharpe_ratio: Decimal
    total_trades: int


def compute_annualized_sharpe(
    daily_points: Sequence[tuple[int, Decimal]],
    annualization_days: int,
    risk_free_rate_annual: Decimal,
) -> Decimal:
    """Compute annualized Sharpe Ratio from (utc_day, equity) snapshots using effective elapsed days."""
    if len(daily_points) < 3 or annualization_days < 1:
        return Decimal("0")

    returns: list[float] = []
    elapsed_days: list[int] = []
    for idx in range(1, len(daily_points)):
        prev_day, prev_eq = daily_points[idx - 1]
        curr_day, curr_eq = daily_points[idx]
        day_diff = curr_day - prev_day
        if day_diff <= 0 or prev_eq <= Decimal("0"):
            continue
        ret = float((curr_eq - prev_eq) / prev_eq)
        returns.append(ret)
        elapsed_days.append(day_diff)

    n = len(returns)
    if n < 2:
        return Decimal("0")

    avg_elapsed = sum(elapsed_days) / n
    if avg_elapsed <= 0.0:
        return Decimal("0")

    periods_per_year = float(annualization_days) / avg_elapsed
    rf_per_period = float(risk_free_rate_annual) / periods_per_year
    mean_ret = sum(returns) / n
    variance = sum((r - mean_ret) ** 2 for r in returns) / (n - 1)
    if variance <= 0.0:
        return Decimal("0")
    std_dev = math.sqrt(variance)
    if std_dev <= 0.0:
        return Decimal("0")

    sharpe = ((mean_ret - rf_per_period) / std_dev) * math.sqrt(periods_per_year)
    return Decimal(f"{sharpe:.4f}")


def compute_trade_bootstrap_p_value(
    trades: Sequence[SimulatedTrade],
    iterations: int,
    seed: int,
) -> Decimal | None:
    """Estimate one-sided bootstrap p-value P(mean trade return_pct <= 0) deterministically."""
    if len(trades) < 2 or iterations < 1:
        return None
    rets = [float(t.return_pct) for t in trades]
    n = len(rets)
    rng = random.Random(seed)
    non_positive = 0
    for _ in range(iterations):
        sample = rng.choices(rets, k=n)
        if sum(sample) <= 0.0:
            non_positive += 1
    return Decimal(f"{non_positive / iterations:.4f}")


def apply_cli_overrides(
    cfg: AgentConfig,
    *,
    candles_dir: str | None = None,
    watchlist_csv: str | None = None,
) -> AgentConfig:
    """Apply optional CLI --candles-dir and --watchlist overrides with strict leader-gate validation."""
    out_cfg = cfg
    if candles_dir is not None and candles_dir.strip():
        out_cfg = replace(
            out_cfg,
            backtest=replace(out_cfg.backtest, candles_dir=candles_dir.strip()),
        )
    if watchlist_csv is not None and watchlist_csv.strip():
        symbols = tuple(s.strip().upper() for s in watchlist_csv.split(",") if s.strip())
        if not symbols:
            raise ValueError("--watchlist override produced an empty symbol list.")
        if len(set(symbols)) != len(symbols):
            raise ValueError(f"--watchlist override contains duplicate symbols: {symbols}")
        if (
            out_cfg.strategy.common.leader_regime_enabled
            and out_cfg.strategy.common.leader_regime_symbol not in symbols
        ):
            raise ValueError(
                f"leader_regime_enabled is true and requires {out_cfg.strategy.common.leader_regime_symbol!r} "
                f"in --watchlist {list(symbols)}."
            )
        out_cfg = replace(
            out_cfg,
            exchange=replace(out_cfg.exchange, watchlist=symbols),
        )
    return out_cfg


def align_candles(
    candles_by_symbol: dict[str, list[Candle]],
) -> tuple[list[int], dict[str, dict[int, int]]]:
    """Compute common sorted timestamps and index maps across all watchlist symbols."""
    timestamp_sets = [{c.open_time_ms for c in series} for series in candles_by_symbol.values()]
    common_timestamps = sorted(set.intersection(*timestamp_sets))
    index_by_symbol: dict[str, dict[int, int]] = {}
    for sym, series in candles_by_symbol.items():
        ts_to_idx = {c.open_time_ms: idx for idx, c in enumerate(series)}
        index_by_symbol[sym] = {ts: ts_to_idx[ts] for ts in common_timestamps}
    return common_timestamps, index_by_symbol


def compute_buy_and_hold_benchmark(
    *,
    candles_by_symbol: dict[str, list[Candle]],
    watchlist: tuple[str, ...],
    start_bar_offset: int,
    end_bar_offset: int | None = None,
) -> BuyAndHoldBenchmark:
    """Compute equal-weight and per-symbol buy-and-hold return and MaxDD over the exact window."""
    common_ts, index_by_sym = align_candles(candles_by_symbol)
    stop_idx = len(common_ts) if end_bar_offset is None else min(len(common_ts), end_bar_offset)
    if start_bar_offset >= stop_idx:
        raise ValueError("Invalid window for buy-and-hold benchmark.")

    start_ts = common_ts[start_bar_offset]
    end_ts = common_ts[stop_idx - 1]
    per_sym_ret: dict[str, Decimal] = {}
    per_sym_dd: dict[str, Decimal] = {}
    start_prices: dict[str, Decimal] = {}

    for sym in watchlist:
        start_price = candles_by_symbol[sym][index_by_sym[sym][start_ts]].open
        end_price = candles_by_symbol[sym][index_by_sym[sym][end_ts]].close
        start_prices[sym] = start_price
        per_sym_ret[sym] = ((end_price - start_price) / start_price) * Decimal("100")

        peak = Decimal("0")
        mdd = Decimal("0")
        for step in range(start_bar_offset, stop_idx):
            close_price = candles_by_symbol[sym][index_by_sym[sym][common_ts[step]]].close
            if close_price > peak:
                peak = close_price
            if peak > Decimal("0"):
                dd = ((peak - close_price) / peak) * Decimal("100")
                if dd > mdd:
                    mdd = dd
        per_sym_dd[sym] = mdd

    weight = Decimal("1") / Decimal(len(watchlist))
    basket_peak = Decimal("0")
    basket_mdd = Decimal("0")
    basket_val = Decimal("1")
    for step in range(start_bar_offset, stop_idx):
        ts = common_ts[step]
        basket_val = sum(
            (
                weight * (candles_by_symbol[sym][index_by_sym[sym][ts]].close / start_prices[sym])
                for sym in watchlist
            ),
            Decimal("0"),
        )
        if basket_val > basket_peak:
            basket_peak = basket_val
        if basket_peak > Decimal("0"):
            dd = ((basket_peak - basket_val) / basket_peak) * Decimal("100")
            if dd > basket_mdd:
                basket_mdd = dd

    basket_ret = (basket_val - Decimal("1")) * Decimal("100")
    return BuyAndHoldBenchmark(
        basket_return_pct=basket_ret,
        basket_max_drawdown_pct=basket_mdd,
        per_symbol_return_pct=per_sym_ret,
        per_symbol_max_drawdown_pct=per_sym_dd,
    )


def format_timeframe_label(cfg: AgentConfig) -> str:
    """Format a human-readable timeframe label for Stage 1 reports."""
    if cfg.strategy.mtf.enabled:
        return (
            f"MTF Regime `{cfg.strategy.mtf.regime_interval}` "
            f"({cfg.strategy.mtf.regime_interval_seconds}s) -> "
            f"Entry `{cfg.exchange.candle_interval}` ({cfg.exchange.candle_interval_seconds}s), "
            f"regime_bar_entry=`{str(cfg.strategy.mtf.allow_regime_bar_entry).lower()}`"
        )
    return f"`{cfg.exchange.candle_interval}` ({cfg.exchange.candle_interval_seconds}s)"


def load_regime_candles_if_enabled(cfg: AgentConfig) -> dict[str, list[Candle]] | None:
    """Load cached higher-timeframe regime candles when MTF mode is enabled."""
    if not cfg.strategy.mtf.enabled:
        return None
    return {
        sym: load_cached_candles(
            cfg.backtest.candles_dir, sym, cfg.strategy.mtf.regime_interval
        )
        for sym in cfg.exchange.watchlist
    }


def resolve_aligned_start_bar(
    *,
    cfg: AgentConfig,
    common_ts: list[int],
    index_by_sym: dict[str, dict[int, int]],
    candles_by_symbol: dict[str, list[Candle]],
    regime_candles_by_symbol: dict[str, list[Candle]] | None,
    warmup_bars: int,
) -> int:
    """Resolve the aligned start bar satisfying entry (and, when MTF is enabled, regime) warmup."""
    if not cfg.strategy.mtf.enabled:
        return warmup_bars
    if regime_candles_by_symbol is None:
        raise ValueError("MTF mode is enabled but regime_candles_by_symbol was not provided.")
    regime_idx_map_by_sym = {
        sym: build_regime_index_map(candles_by_symbol[sym], regime_candles_by_symbol[sym])
        for sym in cfg.exchange.watchlist
    }
    return compute_mtf_aligned_start(
        common_ts=common_ts,
        index_by_sym=index_by_sym,
        regime_idx_map_by_sym=regime_idx_map_by_sym,
        watchlist=cfg.exchange.watchlist,
        warmup_bars=warmup_bars,
    )


def compute_mtf_aligned_start(
    *,
    common_ts: list[int],
    index_by_sym: dict[str, dict[int, int]],
    regime_idx_map_by_sym: dict[str, list[int | None]],
    watchlist: tuple[str, ...],
    warmup_bars: int,
) -> int:
    """Return the earliest common_ts index where both entry and regime series satisfy `warmup_bars`."""
    for pos_step in range(warmup_bars, len(common_ts)):
        ts = common_ts[pos_step]
        ready = True
        for sym in watchlist:
            bar_idx = index_by_sym[sym][ts]
            if bar_idx < warmup_bars:
                ready = False
                break
            r_idx = regime_idx_map_by_sym[sym][bar_idx]
            if r_idx is None or r_idx < warmup_bars:
                ready = False
                break
        if ready:
            return pos_step
    raise ValueError(
        f"Insufficient regime history to satisfy warmup_bars={warmup_bars} across {watchlist}."
    )


@dataclass(frozen=True)
class SimulationContext:
    """Reusable aligned candle index, gap count, and MTF mapping across simulation runs."""

    common_ts: list[int]
    index_by_sym: dict[str, dict[int, int]]
    candle_gaps: int
    regime_idx_map_by_sym: dict[str, list[int | None]]


@dataclass(frozen=True)
class PreparedStrategyCache:
    """Reusable causal indicator series and warmup start index for one strategy."""

    prepared_by_sym: dict[str, Any]
    regime_prepared_by_sym: dict[str, Any]
    warmup_start: int


def build_simulation_context(
    *,
    config: AgentConfig,
    candles_by_symbol: dict[str, list[Candle]],
    regime_candles_by_symbol: dict[str, list[Candle]] | None = None,
) -> SimulationContext:
    """Compute common timestamps, gap count, and MTF index mapping once for repeated simulations."""
    watchlist = config.exchange.watchlist
    common_ts, index_by_sym = align_candles(candles_by_symbol)
    if not common_ts:
        raise ValueError("No overlapping candle timestamps found across watchlist.")

    mtf_enabled = config.strategy.mtf.enabled
    if mtf_enabled:
        if regime_candles_by_symbol is None:
            raise ValueError("MTF mode is enabled but regime_candles_by_symbol was not provided.")
        missing_regime = [sym for sym in watchlist if sym not in regime_candles_by_symbol]
        if missing_regime:
            raise ValueError(
                f"MTF mode is enabled but regime_candles_by_symbol is missing symbols: {missing_regime}"
            )

    candle_gaps = max(
        count_candle_gaps(candles_by_symbol[sym], config.exchange.candle_interval_seconds)
        for sym in watchlist
    )
    if mtf_enabled and regime_candles_by_symbol is not None:
        regime_gaps = max(
            count_candle_gaps(
                regime_candles_by_symbol[sym],
                config.strategy.mtf.regime_interval_seconds,
            )
            for sym in watchlist
        )
        candle_gaps = max(candle_gaps, regime_gaps)

    regime_idx_map_by_sym = (
        {
            sym: build_regime_index_map(candles_by_symbol[sym], regime_candles_by_symbol[sym])
            for sym in watchlist
        }
        if mtf_enabled and regime_candles_by_symbol is not None
        else {}
    )
    return SimulationContext(
        common_ts=common_ts,
        index_by_sym=index_by_sym,
        candle_gaps=candle_gaps,
        regime_idx_map_by_sym=regime_idx_map_by_sym,
    )


def prepare_strategy_cache(
    *,
    config: AgentConfig,
    strategy: TradingStrategy,
    candles_by_symbol: dict[str, list[Candle]],
    regime_candles_by_symbol: dict[str, list[Candle]] | None,
    sim_context: SimulationContext,
) -> PreparedStrategyCache:
    """Precompute causal strategy indicator series and warmup start index once across folds."""
    watchlist = config.exchange.watchlist
    mtf_enabled = config.strategy.mtf.enabled
    prepared_by_sym = {sym: strategy.prepare(candles_by_symbol[sym]) for sym in watchlist}
    regime_prepared_by_sym = (
        {sym: strategy.prepare(regime_candles_by_symbol[sym]) for sym in watchlist}
        if mtf_enabled and regime_candles_by_symbol is not None
        else {}
    )
    if mtf_enabled:
        warmup_start = compute_mtf_aligned_start(
            common_ts=sim_context.common_ts,
            index_by_sym=sim_context.index_by_sym,
            regime_idx_map_by_sym=sim_context.regime_idx_map_by_sym,
            watchlist=watchlist,
            warmup_bars=strategy.warmup_bars,
        )
    else:
        warmup_start = strategy.warmup_bars
    return PreparedStrategyCache(
        prepared_by_sym=prepared_by_sym,
        regime_prepared_by_sym=regime_prepared_by_sym,
        warmup_start=warmup_start,
    )


def run_simulation(
    *,
    config: AgentConfig,
    strategy: TradingStrategy,
    candles_by_symbol: dict[str, list[Candle]],
    market_rules: dict[str, MarketRules],
    initial_capital_usdc: Decimal,
    start_bar_offset: int = 0,
    end_bar_offset: int | None = None,
    regime_candles_by_symbol: dict[str, list[Candle]] | None = None,
    sim_context: SimulationContext | None = None,
    prepared_cache: PreparedStrategyCache | None = None,
) -> BacktestSummary:
    """Run strictly causal next-bar-open portfolio simulation for any TradingStrategy."""
    watchlist = config.exchange.watchlist
    mtf_enabled = config.strategy.mtf.enabled
    ctx = sim_context or build_simulation_context(
        config=config,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
    )
    prep_cache = prepared_cache or prepare_strategy_cache(
        config=config,
        strategy=strategy,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=ctx,
    )

    common_ts = ctx.common_ts
    index_by_sym = ctx.index_by_sym
    candle_gaps = ctx.candle_gaps
    regime_idx_map_by_sym = ctx.regime_idx_map_by_sym
    prepared_by_sym = prep_cache.prepared_by_sym
    regime_prepared_by_sym = prep_cache.regime_prepared_by_sym
    warmup_start = prep_cache.warmup_start

    stop_idx = len(common_ts) if end_bar_offset is None else min(len(common_ts), end_bar_offset)
    effective_start = max(start_bar_offset, warmup_start)
    if effective_start >= stop_idx:
        raise ValueError(
            f"Insufficient bars for {strategy.name}: start={effective_start} >= stop={stop_idx}"
        )

    free_usdc = initial_capital_usdc
    positions: dict[str, _SimPosition] = {}
    cooldown_until: dict[str, int] = {sym: 0 for sym in watchlist}
    pending_exits: dict[str, str] = {}
    pending_entries: list[EntryCandidate] = []
    trades: list[SimulatedTrade] = []
    skipped_min_notional: dict[str, int] = {sym: 0 for sym in watchlist}
    skipped_reserve = 0
    skipped_risk_cap = 0
    trades_by_symbol: dict[str, int] = {sym: 0 for sym in watchlist}

    hwm = initial_capital_usdc
    max_drawdown = Decimal("0")
    fee_rate = config.backtest.taker_fee_pct
    slip_rate = config.backtest.slippage_pct
    cooldown_bars = strategy.common_config.reentry_cooldown_bars
    cooldown_step_bars = (
        cooldown_bars
        * (config.strategy.mtf.regime_interval_seconds // config.exchange.candle_interval_seconds)
        if mtf_enabled
        else cooldown_bars
    )

    # Diagnostic tracking for live circuit breaker breach counts (simulation remains unhalted)
    daily_baseline = initial_capital_usdc
    last_utc_day: int | None = None
    last_day_equity = initial_capital_usdc
    first_utc_day = common_ts[effective_start] // 86_400_000
    daily_points: list[tuple[int, Decimal]] = [(first_utc_day - 1, initial_capital_usdc)]
    daily_halt_breaches = 0
    drawdown_halt_breaches = 0
    in_daily_breach = False
    in_dd_breach = False

    for pos_step in range(effective_start, stop_idx):
        ts = common_ts[pos_step]

        # A. Execute trend exits queued from the prior closed bar at THIS bar's open (next-bar-open)
        exited_this_bar: set[str] = set()
        for sym, exit_reason in list(pending_exits.items()):
            if sym not in positions:
                continue
            pos = positions.pop(sym)
            candle = candles_by_symbol[sym][index_by_sym[sym][ts]]
            exit_fill_price = candle.open * (Decimal("1") - slip_rate)
            gross_proceeds = pos.qty * exit_fill_price
            exit_fee = gross_proceeds * fee_rate
            net_proceeds = gross_proceeds - exit_fee
            free_usdc += net_proceeds

            cost_basis = (pos.qty * pos.entry_price) + pos.entry_fee_usdc
            net_pnl = net_proceeds - cost_basis
            ret_pct = (net_pnl / cost_basis) * Decimal("100") if cost_basis > 0 else Decimal("0")
            trades.append(
                SimulatedTrade(
                    symbol=sym,
                    qty=pos.qty,
                    entry_price=pos.entry_price,
                    exit_price=exit_fill_price,
                    net_pnl_usdc=net_pnl,
                    return_pct=ret_pct,
                    exit_reason=exit_reason,
                    bars_held=pos_step - pos.entry_bar,
                    entry_time_ms=pos.entry_time_ms,
                    exit_time_ms=ts,
                    entry_fee_usdc=pos.entry_fee_usdc,
                    exit_fee_usdc=exit_fee,
                )
            )
            trades_by_symbol[sym] += 1
            exited_this_bar.add(sym)
        pending_exits.clear()

        # B. Execute entry candidates queued from the prior closed bar at THIS bar's open
        open_equity = free_usdc
        for sym, pos in positions.items():
            open_equity += pos.qty * candles_by_symbol[sym][index_by_sym[sym][ts]].open

        for cand in pending_entries:
            sym = cand.symbol
            if sym in positions or sym in exited_this_bar:
                continue
            rules = market_rules[sym]
            candle = candles_by_symbol[sym][index_by_sym[sym][ts]]
            entry_fill_price = candle.open * (Decimal("1") + slip_rate)
            # Re-anchor stop distance relative to actual open fill if open gapped down/up
            floored_stop = floor_to_scale(cand.initial_stop_price, rules.price_scale)
            if floored_stop <= Decimal("0") or floored_stop >= entry_fill_price:
                continue

            # Ensure deployable quote leaves room for BOTH reserve and entry taker fee
            open_count = len(positions)
            current_open_risk_usdc = sum(
                (
                    compute_open_position_risk_usdc(
                        qty=pos.qty,
                        mark_price=candles_by_symbol[open_sym][index_by_sym[open_sym][ts]].open,
                        stop_price=pos.stop_price,
                    )
                    for open_sym, pos in positions.items()
                ),
                Decimal("0"),
            )
            effective_free_for_sizing = adjust_free_quote_for_entry_fee(
                free_quote_usdc=free_usdc,
                effective_equity_usdc=open_equity,
                fee_rate=fee_rate,
                risk_cfg=config.risk,
            )
            sizing = calculate_position_size(
                effective_equity_usdc=open_equity,
                free_quote_usdc=effective_free_for_sizing,
                entry_price=entry_fill_price,
                stop_price=floored_stop,
                market_rules=rules,
                risk_cfg=config.risk,
                open_position_count=open_count,
                current_open_risk_usdc=current_open_risk_usdc,
            )
            if not sizing.approved:
                if sizing.reason == "SKIPPED_BELOW_MIN_NOTIONAL":
                    skipped_min_notional[sym] += 1
                elif sizing.reason == "INSUFFICIENT_RESERVE":
                    skipped_reserve += 1
                elif sizing.reason in ("MAX_OPEN_POSITIONS_REACHED", "MAX_OPEN_RISK_REACHED"):
                    skipped_risk_cap += 1
                continue

            entry_notional = sizing.quantity * entry_fill_price
            entry_fee = entry_notional * fee_rate
            total_cost = entry_notional + entry_fee
            if (free_usdc - total_cost) < Decimal("0"):
                skipped_reserve += 1
                continue

            free_usdc -= total_cost
            positions[sym] = _SimPosition(
                symbol=sym,
                qty=sizing.quantity,
                entry_price=entry_fill_price,
                entry_fee_usdc=entry_fee,
                stop_price=floored_stop,
                entry_bar=pos_step,
                entry_time_ms=ts,
                initial_stop_price=floored_stop,
                peak_price=entry_fill_price,
            )
        pending_entries.clear()

        # C. Intrabar protective STOP checks on THIS bar (including same-bar whipsaw on fresh entries)
        for sym in list(positions.keys()):
            pos = positions[sym]
            candle = candles_by_symbol[sym][index_by_sym[sym][ts]]
            if candle.high > pos.peak_price:
                pos.peak_price = candle.high

            exit_fill_price: Decimal | None = None
            if candle.open <= pos.stop_price:
                exit_fill_price = candle.open * (Decimal("1") - slip_rate)
            elif candle.low <= pos.stop_price:
                exit_fill_price = pos.stop_price * (Decimal("1") - slip_rate)

            if exit_fill_price is not None:
                gross_proceeds = pos.qty * exit_fill_price
                exit_fee = gross_proceeds * fee_rate
                net_proceeds = gross_proceeds - exit_fee
                free_usdc += net_proceeds

                cost_basis = (pos.qty * pos.entry_price) + pos.entry_fee_usdc
                net_pnl = net_proceeds - cost_basis
                ret_pct = (net_pnl / cost_basis) * Decimal("100") if cost_basis > 0 else Decimal("0")
                trades.append(
                    SimulatedTrade(
                        symbol=sym,
                        qty=pos.qty,
                        entry_price=pos.entry_price,
                        exit_price=exit_fill_price,
                        net_pnl_usdc=net_pnl,
                        return_pct=ret_pct,
                        exit_reason="STOP_TRIGGERED",
                        bars_held=pos_step - pos.entry_bar,
                        entry_time_ms=pos.entry_time_ms,
                        exit_time_ms=ts,
                        entry_fee_usdc=pos.entry_fee_usdc,
                        exit_fee_usdc=exit_fee,
                    )
                )
                trades_by_symbol[sym] += 1
                cooldown_until[sym] = pos_step + cooldown_step_bars
                exited_this_bar.add(sym)
                del positions[sym]

        # D. End-of-bar equity, drawdown, and live circuit-breaker diagnostics
        equity = free_usdc
        for sym, pos in positions.items():
            equity += pos.qty * candles_by_symbol[sym][index_by_sym[sym][ts]].close

        utc_day = ts // 86_400_000
        if last_utc_day is None or utc_day != last_utc_day:
            if last_utc_day is not None:
                daily_points.append((last_utc_day, last_day_equity))
            daily_baseline = equity
            last_utc_day = utc_day
            in_daily_breach = False
        last_day_equity = equity

        if equity > hwm:
            hwm = equity
            in_dd_breach = False
        if hwm > Decimal("0"):
            dd = (hwm - equity) / hwm
            if dd > max_drawdown:
                max_drawdown = dd

        cb = evaluate_circuit_breakers(
            equity_usdc=equity,
            daily_baseline_usdc=daily_baseline,
            hwm_usdc=hwm,
            consecutive_errors=0,
            risk_cfg=config.risk,
        )
        if cb.daily_loss_pct > config.risk.daily_loss_halt_pct and not in_daily_breach:
            daily_halt_breaches += 1
            in_daily_breach = True
        if cb.drawdown_pct > config.risk.max_drawdown_halt_pct and not in_dd_breach:
            drawdown_halt_breaches += 1
            in_dd_breach = True

        # E. End-of-bar open position evaluation (exits queued for NEXT bar open; ratchets active for next bar)
        for sym, pos in positions.items():
            bar_idx = index_by_sym[sym][ts]
            rules = market_rules[sym]
            if mtf_enabled and regime_candles_by_symbol is not None:
                regime_idx = regime_idx_map_by_sym[sym][bar_idx]
                action = evaluate_mtf_open(
                    strategy=strategy,
                    symbol=sym,
                    entry_candle=candles_by_symbol[sym][bar_idx],
                    regime_candles=regime_candles_by_symbol[sym],
                    regime_bar_index=regime_idx,
                    regime_prepared=regime_prepared_by_sym[sym],
                    current_stop_price=pos.stop_price,
                    tick_size=rules.tick_size,
                    entry_price=pos.entry_price,
                    initial_stop_price=pos.initial_stop_price,
                    peak_price=pos.peak_price,
                )
            else:
                action = strategy.evaluate_open(
                    symbol=sym,
                    candles=candles_by_symbol[sym],
                    bar_index=bar_idx,
                    prepared=prepared_by_sym[sym],
                    current_stop_price=pos.stop_price,
                    tick_size=rules.tick_size,
                    entry_price=pos.entry_price,
                    initial_stop_price=pos.initial_stop_price,
                    peak_price=pos.peak_price,
                )
            if isinstance(action, ExitSignal):
                pending_exits[sym] = action.reason
            elif isinstance(action, RatchetSignal):
                pos.stop_price = floor_to_scale(action.new_stop_price, rules.price_scale)

        # F. End-of-bar entry evaluation (queued for NEXT bar open)
        leader_sym = config.strategy.common.leader_regime_symbol
        leader_enabled = config.strategy.common.leader_regime_enabled
        if leader_enabled and leader_sym in candles_by_symbol:
            leader_bar = index_by_sym[leader_sym][ts]
            if mtf_enabled and regime_candles_by_symbol is not None:
                leader_candles = regime_candles_by_symbol[leader_sym]
                leader_idx = regime_idx_map_by_sym[leader_sym][leader_bar]
                leader_prep = regime_prepared_by_sym[leader_sym]
            else:
                leader_candles = candles_by_symbol[leader_sym]
                leader_idx = leader_bar
                leader_prep = prepared_by_sym[leader_sym]
        else:
            leader_candles = None
            leader_idx = None
            leader_prep = None

        candidates: list[EntryCandidate] = []
        for sym in watchlist:
            if sym in positions or sym in exited_this_bar:
                continue
            if not is_leader_regime_allowed(
                strategy=strategy,
                symbol=sym,
                leader_regime_enabled=leader_enabled,
                leader_regime_symbol=leader_sym,
                leader_candles=leader_candles,
                leader_bar_index=leader_idx,
                leader_prepared=leader_prep,
            ):
                continue
            bar_idx = index_by_sym[sym][ts]
            cooldown_rem = max(0, cooldown_until[sym] - pos_step)
            if mtf_enabled and regime_candles_by_symbol is not None:
                regime_idx = regime_idx_map_by_sym[sym][bar_idx]
                cand = evaluate_mtf_entry(
                    strategy=strategy,
                    symbol=sym,
                    entry_candles=candles_by_symbol[sym],
                    entry_bar_index=bar_idx,
                    entry_prepared=prepared_by_sym[sym],
                    regime_candles=regime_candles_by_symbol[sym],
                    regime_bar_index=regime_idx,
                    regime_prepared=regime_prepared_by_sym[sym],
                    regime_interval=config.strategy.mtf.regime_interval,
                    allow_regime_bar_entry=config.strategy.mtf.allow_regime_bar_entry,
                    has_open_position=False,
                    cooldown_remaining_bars=cooldown_rem,
                )
            else:
                cand = strategy.evaluate_entry(
                    symbol=sym,
                    candles=candles_by_symbol[sym],
                    bar_index=bar_idx,
                    prepared=prepared_by_sym[sym],
                    has_open_position=False,
                    cooldown_remaining_bars=cooldown_rem,
                )
            if cand is not None:
                candidates.append(cand)

        pending_entries = rank_entry_candidates(candidates, watchlist)

    # Final net-liquidation equity (deduct exit slippage and taker fee on any still-open positions)
    last_ts = common_ts[stop_idx - 1]
    final_equity = free_usdc
    open_positions_list: list[OpenSimulatedPosition] = []
    for sym, pos in positions.items():
        bar_idx = index_by_sym[sym][last_ts]
        mark_price = candles_by_symbol[sym][bar_idx].close
        liq_price = mark_price * (Decimal("1") - slip_rate)
        final_equity += (pos.qty * liq_price) * (Decimal("1") - fee_rate)
        open_positions_list.append(
            OpenSimulatedPosition(
                symbol=sym,
                qty=pos.qty,
                entry_time_ms=pos.entry_time_ms,
                entry_price=pos.entry_price,
                entry_fee_usdc=pos.entry_fee_usdc,
                current_stop_price=pos.stop_price,
                mark_price=mark_price,
                bars_held=(stop_idx - 1) - pos.entry_bar,
            )
        )

    bars_evaluated = stop_idx - effective_start
    total_return_pct = ((final_equity - initial_capital_usdc) / initial_capital_usdc) * Decimal("100")

    years = (bars_evaluated * config.exchange.candle_interval_seconds) / (365.25 * 86_400)
    if years > 0 and final_equity > Decimal("0"):
        cagr_float = (float(final_equity / initial_capital_usdc) ** (1.0 / years) - 1.0) * 100.0
        cagr_pct = Decimal(f"{cagr_float:.4f}")
    else:
        cagr_pct = Decimal("0")

    max_dd_pct = max_drawdown * Decimal("100")
    calmar_ratio = (cagr_pct / max_dd_pct) if max_dd_pct > Decimal("0") else Decimal("0")

    trade_count = len(trades)
    wins = [t for t in trades if t.net_pnl_usdc > 0]
    losses = [t for t in trades if t.net_pnl_usdc <= 0]
    win_rate = (Decimal(len(wins)) / Decimal(trade_count) * Decimal("100")) if trade_count else Decimal("0")
    gross_wins = sum((t.net_pnl_usdc for t in wins), Decimal("0"))
    gross_losses = abs(sum((t.net_pnl_usdc for t in losses), Decimal("0")))
    if gross_losses > Decimal("0"):
        profit_factor = gross_wins / gross_losses
    elif gross_wins > Decimal("0"):
        profit_factor = config.backtest.no_loss_profit_factor_cap
    else:
        profit_factor = Decimal("0")
    closed_pnl = sum((t.net_pnl_usdc for t in trades), Decimal("0"))
    expectancy = (closed_pnl / Decimal(trade_count)) if trade_count else Decimal("0")

    sorted_pnls = sorted((t.net_pnl_usdc for t in trades), reverse=True)
    top3_pnl = sum(sorted_pnls[:3], Decimal("0"))
    excl_top3 = closed_pnl - top3_pnl

    if last_utc_day is not None:
        daily_points.append((last_utc_day, final_equity))
    sharpe_ratio = compute_annualized_sharpe(
        daily_points,
        config.backtest.sharpe_annualization_days,
        config.backtest.sharpe_risk_free_rate_annual,
    )
    bootstrap_p_value = compute_trade_bootstrap_p_value(
        trades,
        config.backtest.bootstrap_iterations,
        config.backtest.bootstrap_seed,
    )

    return BacktestSummary(
        strategy_name=strategy.name,
        initial_capital_usdc=initial_capital_usdc,
        final_equity_usdc=final_equity,
        total_return_pct=total_return_pct,
        cagr_pct=cagr_pct,
        max_drawdown_pct=max_dd_pct,
        calmar_ratio=calmar_ratio,
        trade_count=trade_count,
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        expectancy_usdc=expectancy,
        closed_pnl_usdc=closed_pnl,
        top3_trades_pnl_usdc=top3_pnl,
        pnl_excl_top3_usdc=excl_top3,
        daily_halt_breaches=daily_halt_breaches,
        drawdown_halt_breaches=drawdown_halt_breaches,
        open_positions_at_end=len(positions),
        candle_gaps_detected=candle_gaps,
        skipped_min_notional=skipped_min_notional,
        skipped_insufficient_reserve=skipped_reserve,
        skipped_risk_cap=skipped_risk_cap,
        trades_by_symbol=trades_by_symbol,
        bars_evaluated=bars_evaluated,
        trades=tuple(trades),
        open_positions=tuple(open_positions_list),
        sharpe_ratio=sharpe_ratio,
        bootstrap_p_value=bootstrap_p_value,
    )


def _fmt_utc(ts_ms: int) -> str:
    """Format an epoch-millisecond timestamp as UTC YYYY-MM-DD HH:MM."""
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def _compute_profit_factor(trades: list[SimulatedTrade] | tuple[SimulatedTrade, ...], no_loss_cap: Decimal) -> Decimal:
    """Compute profit factor for a sequence of closed trades."""
    if not trades:
        return Decimal("0")
    gross_wins = sum((t.net_pnl_usdc for t in trades if t.net_pnl_usdc > 0), Decimal("0"))
    gross_losses = abs(sum((t.net_pnl_usdc for t in trades if t.net_pnl_usdc <= 0), Decimal("0")))
    if gross_losses > Decimal("0"):
        return gross_wins / gross_losses
    if gross_wins > Decimal("0"):
        return no_loss_cap
    return Decimal("0")


def format_trades_report(
    *,
    cfg: AgentConfig,
    summary: BacktestSummary,
    market_rules: dict[str, MarketRules],
    start_dt: str,
    end_dt: str,
    generated_at: str,
) -> str:
    """Format a Markdown report of all simulated buy/sell trades for visual inspection."""
    quote = cfg.exchange.quote_currency
    wins_count = sum(1 for t in summary.trades if t.net_pnl_usdc > 0)
    losses_count = summary.trade_count - wins_count
    lines: list[str] = [
        "# Backtest Buy/Sell Trade Log",
        "",
        f"- **Generated:** {generated_at}",
        f"- **Active Strategy:** `{summary.strategy_name}`",
        f"- **Timeframe:** {format_timeframe_label(cfg)}",
        f"- **Data Window:** {start_dt} to {end_dt} ({summary.bars_evaluated} evaluated `{cfg.exchange.candle_interval}` bars)",
        f"- **Initial Capital:** ${summary.initial_capital_usdc:.2f} {quote}",
        f"- **Final Net-Liquidation Equity:** ${summary.final_equity_usdc:.2f} {quote} ({summary.total_return_pct:+.2f}%)",
        f"- **Closed Trades:** {summary.trade_count} (Wins: {wins_count}, Losses: {losses_count}, Win Rate: {summary.win_rate_pct:.1f}%)",
        f"- **Open Positions at End:** {summary.open_positions_at_end}",
        f"- **Cost Assumptions:** Taker fee `{cfg.backtest.taker_fee_pct * 100:.2f}%` + Slippage `{cfg.backtest.slippage_pct * 100:.2f}%` per leg",
        "",
        "## 1. Per-Symbol Summary",
        "",
        f"| Symbol | Trades | Win Rate | Total Qty | Total Buy Cost ({quote}) | Total Fees ({quote}) | Net PnL ({quote}) | Avg Return | Profit Factor | Avg Bars Held |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    trades_by_sym: dict[str, list[SimulatedTrade]] = {sym: [] for sym in cfg.exchange.watchlist}
    for trade in summary.trades:
        trades_by_sym.setdefault(trade.symbol, []).append(trade)

    total_buy_cost_all = Decimal("0")
    total_fees_all = Decimal("0")
    total_pnl_all = Decimal("0")
    total_return_sum_all = Decimal("0")
    total_bars_all = 0

    for sym, sym_trades in trades_by_sym.items():
        rules = market_rules[sym]
        q_scale = rules.quantity_scale
        n = len(sym_trades)
        if n == 0:
            lines.append(
                f"| `{sym}` | 0 | 0.0% | {Decimal('0'):.{q_scale}f} | 0.00 | 0.0000 | +0.00 | +0.00% | 0.00 | 0.0 |"
            )
            continue
        sym_wins = sum(1 for t in sym_trades if t.net_pnl_usdc > 0)
        sym_win_rate = (Decimal(sym_wins) / Decimal(n)) * Decimal("100")
        sym_qty = sum((t.qty for t in sym_trades), Decimal("0"))
        sym_buy_cost = sum(((t.qty * t.entry_price) + t.entry_fee_usdc for t in sym_trades), Decimal("0"))
        sym_fees = sum((t.entry_fee_usdc + t.exit_fee_usdc for t in sym_trades), Decimal("0"))
        sym_pnl = sum((t.net_pnl_usdc for t in sym_trades), Decimal("0"))
        sym_avg_ret = sum((t.return_pct for t in sym_trades), Decimal("0")) / Decimal(n)
        sym_pf = _compute_profit_factor(sym_trades, cfg.backtest.no_loss_profit_factor_cap)
        sym_avg_bars = sum(t.bars_held for t in sym_trades) / n

        total_buy_cost_all += sym_buy_cost
        total_fees_all += sym_fees
        total_pnl_all += sym_pnl
        total_return_sum_all += sum((t.return_pct for t in sym_trades), Decimal("0"))
        total_bars_all += sum(t.bars_held for t in sym_trades)

        lines.append(
            f"| `{sym}` | {n} | {sym_win_rate:.1f}% | {sym_qty:.{q_scale}f} | "
            f"{sym_buy_cost:.2f} | {sym_fees:.4f} | {sym_pnl:+.2f} | "
            f"{sym_avg_ret:+.2f}% | {sym_pf:.2f} | {sym_avg_bars:.1f} |"
        )

    total_n = len(summary.trades)
    if total_n > 0:
        all_avg_ret = total_return_sum_all / Decimal(total_n)
        all_avg_bars = total_bars_all / total_n
        all_pf = _compute_profit_factor(summary.trades, cfg.backtest.no_loss_profit_factor_cap)
        lines.append(
            f"| **Total** | **{total_n}** | **{summary.win_rate_pct:.1f}%** | N/A | "
            f"**{total_buy_cost_all:.2f}** | **{total_fees_all:.4f}** | **{total_pnl_all:+.2f}** | "
            f"**{all_avg_ret:+.2f}%** | **{all_pf:.2f}** | **{all_avg_bars:.1f}** |"
        )
    else:
        lines.append("| **Total** | **0** | **0.0%** | N/A | **0.00** | **0.0000** | **+0.00** | **+0.00%** | **0.00** | **0.0** |")

    lines.extend([
        "",
        "## 2. Closed Buy/Sell Trades",
        "",
    ])

    if not summary.trades:
        lines.append("_No closed trades executed._")
    else:
        lines.extend([
            f"| # | Symbol | Buy Time (UTC) | Buy Price | Qty | Buy Cost ({quote}) | Sell Time (UTC) | Sell Price | Sell Proceeds ({quote}) | Fees ({quote}) | Net PnL ({quote}) | Return | Bars Held | Exit Reason |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for idx, trade in enumerate(summary.trades, start=1):
            rules = market_rules[trade.symbol]
            p_scale = rules.price_scale
            q_scale = rules.quantity_scale
            buy_cost = (trade.qty * trade.entry_price) + trade.entry_fee_usdc
            sell_proceeds = (trade.qty * trade.exit_price) - trade.exit_fee_usdc
            total_fees = trade.entry_fee_usdc + trade.exit_fee_usdc
            lines.append(
                f"| {idx} | `{trade.symbol}` | {_fmt_utc(trade.entry_time_ms)} | "
                f"{trade.entry_price:.{p_scale}f} | {trade.qty:.{q_scale}f} | {buy_cost:.2f} | "
                f"{_fmt_utc(trade.exit_time_ms)} | {trade.exit_price:.{p_scale}f} | {sell_proceeds:.2f} | "
                f"{total_fees:.4f} | {trade.net_pnl_usdc:+.2f} | {trade.return_pct:+.2f}% | "
                f"{trade.bars_held} | `{trade.exit_reason}` |"
            )

    lines.extend([
        "",
        "## 3. Open Positions at End of Window",
        "",
    ])
    if not summary.open_positions:
        lines.append("_None._")
    else:
        lines.extend([
            f"| # | Symbol | Buy Time (UTC) | Buy Price | Qty | Entry Fee ({quote}) | Stop Price | Mark Price (Close) | Bars Held |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for idx, pos in enumerate(summary.open_positions, start=1):
            rules = market_rules[pos.symbol]
            p_scale = rules.price_scale
            q_scale = rules.quantity_scale
            lines.append(
                f"| {idx} | `{pos.symbol}` | {_fmt_utc(pos.entry_time_ms)} | "
                f"{pos.entry_price:.{p_scale}f} | {pos.qty:.{q_scale}f} | {pos.entry_fee_usdc:.4f} | "
                f"{pos.current_stop_price:.{p_scale}f} | {pos.mark_price:.{p_scale}f} | {pos.bars_held} |"
            )

    return "\n".join(lines) + "\n"


def evaluate_regime_breakdown(
    *,
    cfg: AgentConfig,
    strategy: TradingStrategy,
    candles_by_symbol: dict[str, list[Candle]],
    market_rules: dict[str, MarketRules],
    common_ts: Sequence[int],
    aligned_start_bar: int,
    regime_candles_by_symbol: dict[str, list[Candle]] | None = None,
    sim_context: SimulationContext | None = None,
    prepared_cache: PreparedStrategyCache | None = None,
) -> tuple[list[RegimeSegmentResult], list[RegimeAggregate]]:
    """Slice evaluation window into chronological segments classified by BTC/leader B&H return."""
    total_bars = len(common_ts)
    if total_bars - aligned_start_bar < 2:
        return [], []

    segment_bars = (cfg.backtest.regimes.segment_days * 86_400) // cfg.exchange.candle_interval_seconds
    if segment_bars < 2:
        raise ValueError(
            f"backtest.regimes.segment_days ({cfg.backtest.regimes.segment_days}) yields {segment_bars} bars at "
            f"{cfg.exchange.candle_interval}; require at least 2 bars per regime segment"
        )
    bench_sym = (
        cfg.strategy.common.leader_regime_symbol
        if cfg.strategy.common.leader_regime_symbol in cfg.exchange.watchlist
        else cfg.exchange.watchlist[0]
    )

    segments: list[RegimeSegmentResult] = []
    cursor = aligned_start_bar
    seg_idx = 1
    while cursor < total_bars:
        seg_end = min(total_bars, cursor + segment_bars)
        if (total_bars - seg_end) < (segment_bars // 3):
            seg_end = total_bars
        if (seg_end - cursor) < 2:
            break

        bh = compute_buy_and_hold_benchmark(
            candles_by_symbol=candles_by_symbol,
            watchlist=cfg.exchange.watchlist,
            start_bar_offset=cursor,
            end_bar_offset=seg_end,
        )
        res = run_simulation(
            config=cfg,
            strategy=strategy,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            initial_capital_usdc=cfg.backtest.initial_capital_usdc,
            start_bar_offset=cursor,
            end_bar_offset=seg_end,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_context,
            prepared_cache=prepared_cache,
        )
        bench_ret = bh.per_symbol_return_pct[bench_sym]
        if bench_ret >= cfg.backtest.regimes.bull_return_threshold_pct:
            regime = "BULL"
        elif bench_ret <= cfg.backtest.regimes.bear_return_threshold_pct:
            regime = "BEAR"
        else:
            regime = "SIDEWAYS"

        start_str = datetime.fromtimestamp(common_ts[cursor] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        end_str = datetime.fromtimestamp(common_ts[seg_end - 1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        segments.append(
            RegimeSegmentResult(
                segment_index=seg_idx,
                start_dt=start_str,
                end_dt=end_str,
                regime=regime,
                benchmark_symbol=bench_sym,
                benchmark_return_pct=bench_ret,
                strategy_return_pct=res.total_return_pct,
                max_drawdown_pct=res.max_drawdown_pct,
                sharpe_ratio=res.sharpe_ratio,
                trade_count=res.trade_count,
                profit_factor=res.profit_factor,
            )
        )
        cursor = seg_end
        seg_idx += 1

    aggregates: list[RegimeAggregate] = []
    for label in ("BULL", "SIDEWAYS", "BEAR"):
        group = [s for s in segments if s.regime == label]
        if not group:
            continue
        cnt = Decimal(len(group))
        aggregates.append(
            RegimeAggregate(
                regime=label,
                segment_count=len(group),
                avg_strategy_return_pct=sum((s.strategy_return_pct for s in group), Decimal("0")) / cnt,
                avg_benchmark_return_pct=sum((s.benchmark_return_pct for s in group), Decimal("0")) / cnt,
                worst_max_drawdown_pct=max(s.max_drawdown_pct for s in group),
                avg_sharpe_ratio=sum((s.sharpe_ratio for s in group), Decimal("0")) / cnt,
                total_trades=sum(s.trade_count for s in group),
            )
        )
    return segments, aggregates


def run_full_stage1_report(config: AgentConfig | None = None) -> Path:
    """Execute Stage 1 validation report for the active strategy configured in agent_config.toml."""
    cfg = config or load_config()
    active_strategy = build_strategy(cfg.strategy)
    market_rules = load_cached_market_rules(cfg.backtest.candles_dir)
    candles_by_symbol = {
        sym: load_cached_candles(cfg.backtest.candles_dir, sym, cfg.exchange.candle_interval)
        for sym in cfg.exchange.watchlist
    }
    regime_candles_by_symbol = load_regime_candles_if_enabled(cfg)
    sim_ctx = build_simulation_context(
        config=cfg,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
    )
    active_prep_cache = prepare_strategy_cache(
        config=cfg,
        strategy=active_strategy,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
    )
    common_ts = sim_ctx.common_ts
    aligned_start = active_prep_cache.warmup_start

    start_dt = datetime.fromtimestamp(common_ts[aligned_start] / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    end_dt = datetime.fromtimestamp(common_ts[-1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    generated_at = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    baseline = run_simulation(
        config=cfg,
        strategy=active_strategy,
        candles_by_symbol=candles_by_symbol,
        market_rules=market_rules,
        initial_capital_usdc=cfg.backtest.initial_capital_usdc,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
        prepared_cache=active_prep_cache,
    )
    bh = compute_buy_and_hold_benchmark(
        candles_by_symbol=candles_by_symbol,
        watchlist=cfg.exchange.watchlist,
        start_bar_offset=aligned_start,
    )

    timeframe_desc = format_timeframe_label(cfg)
    cooldown_unit = cfg.strategy.mtf.regime_interval if cfg.strategy.mtf.enabled else cfg.exchange.candle_interval

    leader_gate_desc = (
        f"{cfg.strategy.common.leader_regime_symbol} Regime"
        if cfg.strategy.common.leader_regime_enabled
        else "Disabled"
    )
    lines: list[str] = [
        "# Stage 1 Validation & Feasibility Summary",
        "",
        f"- **Generated:** {generated_at}",
        f"- **Active Strategy:** `{active_strategy.name}`",
        f"- **Timeframe:** {timeframe_desc}",
        f"- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation",
        f"- **Data Window:** {start_dt} to {end_dt} ({baseline.bars_evaluated} evaluated `{cfg.exchange.candle_interval}` bars; gaps detected: `{baseline.candle_gaps_detected}`)",
        f"- **Watchlist:** {', '.join(cfg.exchange.watchlist)}",
        f"- **Cost Assumptions:** Taker fee `{cfg.backtest.taker_fee_pct * 100:.2f}%` + Slippage `{cfg.backtest.slippage_pct * 100:.2f}%` per leg",
        f"- **Shared Stop/Cooldown Config:** ATR `{cfg.strategy.common.atr_period}` x `{cfg.strategy.common.atr_stop_multiplier}`, Cooldown `{cfg.strategy.common.reentry_cooldown_bars}` {cooldown_unit} bars, LeaderGate `{leader_gate_desc}`",
        f"- **Active Risk Config:** Risk/Trade `{cfg.risk.risk_per_trade_pct * 100:.2f}%`, Max Asset `{cfg.risk.max_asset_notional_pct * 100:.0f}%`, Min Reserve `{cfg.risk.min_quote_reserve_pct * 100:.0f}%`, MaxPos `{cfg.risk.max_open_positions}`, MaxOpenRisk `{cfg.risk.max_total_open_risk_pct * 100:.2f}%`, DD Halt `{cfg.risk.max_drawdown_halt_pct * 100:.0f}%`",
        "",
        f"## 1. Live {cfg.exchange.name.capitalize()} Market Rules & Buy-and-Hold Benchmark",
        "",
        "| Symbol | State | Price Scale | Quantity Scale | Min Amount | Window B&H Return | Window B&H MaxDD |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]

    for sym in cfg.exchange.watchlist:
        r = market_rules[sym]
        lines.append(
            f"| `{sym}` | {r.state} | {r.price_scale} | {r.quantity_scale} | "
            f"{r.min_amount} {r.quote_asset} | {bh.per_symbol_return_pct[sym]:+.2f}% | "
            f"{bh.per_symbol_max_drawdown_pct[sym]:.2f}% |"
        )
    lines.append(
        f"| **Equal-Weight Basket** | N/A | N/A | N/A | N/A | "
        f"**{bh.basket_return_pct:+.2f}%** | **{bh.basket_max_drawdown_pct:.2f}%** |"
    )

    print(
        f"[{active_strategy.name}] NextBarOpen Capital: ${baseline.initial_capital_usdc:.2f} -> "
        f"${baseline.final_equity_usdc:.2f} ({baseline.total_return_pct:+.2f}%, B&H {bh.basket_return_pct:+.2f}%), "
        f"MaxDD: {baseline.max_drawdown_pct:.2f}%, Sharpe: {baseline.sharpe_ratio:.2f}, "
        f"Trades: {baseline.trade_count}, PF: {baseline.profit_factor:.2f}, "
        f"p={f'{baseline.bootstrap_p_value:.4f}' if baseline.bootstrap_p_value is not None else 'N/A'}, "
        f"ExclTop3: ${baseline.pnl_excl_top3_usdc:+.2f}, Gaps: {baseline.candle_gaps_detected}"
    )

    p_val_str = f"{baseline.bootstrap_p_value:.4f}" if baseline.bootstrap_p_value is not None else "N/A (<2 trades)"
    lines.extend([
        "",
        f"## 2. Baseline Backtest (${cfg.backtest.initial_capital_usdc:.2f} {cfg.exchange.quote_currency} Seed)",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Initial Capital | ${baseline.initial_capital_usdc:.2f} |",
        f"| Final Net-Liquidation Equity | ${baseline.final_equity_usdc:.2f} |",
        f"| Total Return | {baseline.total_return_pct:+.2f}% (vs. Equal-Weight B&H {bh.basket_return_pct:+.2f}%) |",
        f"| CAGR | {baseline.cagr_pct:+.2f}% |",
        f"| Max Drawdown | {baseline.max_drawdown_pct:.2f}% (vs. Equal-Weight B&H {bh.basket_max_drawdown_pct:.2f}%) |",
        f"| Calmar Ratio | {baseline.calmar_ratio:.2f} |",
        f"| Annualized Sharpe Ratio | {baseline.sharpe_ratio:.2f} |",
        f"| Bootstrap p-Value ({cfg.backtest.bootstrap_iterations} resamples) | {p_val_str} |",
        f"| Total Closed Trades | {baseline.trade_count} (Open at end: {baseline.open_positions_at_end}) |",
        f"| Win Rate | {baseline.win_rate_pct:.1f}% |",
        f"| Profit Factor | {baseline.profit_factor:.2f} |",
        f"| Expectancy | ${baseline.expectancy_usdc:+.2f} / trade |",
        f"| Closed PnL / Top-3 Trades / Excl. Top-3 | ${baseline.closed_pnl_usdc:+.2f} / ${baseline.top3_trades_pnl_usdc:+.2f} / ${baseline.pnl_excl_top3_usdc:+.2f} |",
        f"| Live Circuit-Breaker Breaches (Daily {cfg.risk.daily_loss_halt_pct * 100:.0f}% / DD {cfg.risk.max_drawdown_halt_pct * 100:.0f}%) | {baseline.daily_halt_breaches} / {baseline.drawdown_halt_breaches} |",
        f"| Trades by Symbol | {baseline.trades_by_symbol} |",
        f"| Skipped (< minAmount) | {baseline.skipped_min_notional} |",
        f"| Skipped (Reserve / Portfolio Risk Cap) | {baseline.skipped_insufficient_reserve} / {baseline.skipped_risk_cap} |",
        f"| Full Buy/Sell Trade Log | `{cfg.backtest.trades_report_path}` |",
    ])

    from backtest.walk_forward import run_rolling_walk_forward  # noqa: PLC0415

    wf_summary = run_rolling_walk_forward(
        cfg=cfg,
        strategy_name=active_strategy.name,
        candles_by_symbol=candles_by_symbol,
        market_rules=market_rules,
        common_ts=common_ts,
        aligned_start=aligned_start,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
        baseline_prepared=active_prep_cache,
    )
    lines.extend([
        "",
        f"## 3. True Blind Walk-Forward Validation ({wf_summary.mode.capitalize()}, "
        f"{cfg.backtest.walk_forward_train_days}d Train -> {cfg.backtest.walk_forward_test_days}d Unseen Test, "
        f"Step {cfg.backtest.walk_forward_step_days}d)",
        "",
    ])
    if wf_summary.folds:
        lines.extend([
            "| Fold | Unseen Test Period (UTC) | Train-Selected Plateau | Train Return | Blind OOS Return | Blind OOS MaxDD | Blind OOS Sharpe | Trades | PF |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for fold_item in wf_summary.folds:
            oos = fold_item.oos_summary
            lines.append(
                f"| Fold {fold_item.fold_index} | {fold_item.test_start_dt} to {fold_item.test_end_dt} | "
                f"`{fold_item.selected_label}` | {fold_item.train_return_pct:+.2f}% | "
                f"{oos.total_return_pct:+.2f}% | {oos.max_drawdown_pct:.2f}% | "
                f"{oos.sharpe_ratio:.2f} | {oos.trade_count} | {oos.profit_factor:.2f} |"
            )
        lines.extend([
            "",
            f"**Blind Walk-Forward Compounded OOS Return:** `{wf_summary.compounded_oos_return_pct:+.2f}%` "
            f"| **Positive Folds:** `{wf_summary.positive_folds}/{len(wf_summary.folds)}` ({wf_summary.positive_fold_ratio * 100:.0f}%) "
            f"| **Avg OOS Sharpe:** `{wf_summary.avg_oos_sharpe:.2f}` "
            f"| **Baseline Fallbacks:** `{wf_summary.fallback_count}`.",
        ])
    else:
        lines.append("_Insufficient aligned history for one full train+test walk-forward fold._")

    segments, aggregates = evaluate_regime_breakdown(
        cfg=cfg,
        strategy=active_strategy,
        candles_by_symbol=candles_by_symbol,
        market_rules=market_rules,
        common_ts=common_ts,
        aligned_start_bar=aligned_start,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
        prepared_cache=active_prep_cache,
    )
    lines.extend([
        "",
        f"## 4. Market-Regime Performance Breakdown ({cfg.backtest.regimes.segment_days}-Day Segments; "
        f"Bull >= {cfg.backtest.regimes.bull_return_threshold_pct:+.0f}%, "
        f"Bear <= {cfg.backtest.regimes.bear_return_threshold_pct:+.0f}%)",
        "",
    ])
    if segments:
        lines.extend([
            "| Segment | Period (UTC) | Regime | Benchmark B&H | Strategy Return | MaxDD | Sharpe | Trades | PF |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for seg in segments:
            lines.append(
                f"| Seg {seg.segment_index} | {seg.start_dt} to {seg.end_dt} | **{seg.regime}** | "
                f"`{seg.benchmark_symbol}` {seg.benchmark_return_pct:+.2f}% | "
                f"{seg.strategy_return_pct:+.2f}% | {seg.max_drawdown_pct:.2f}% | "
                f"{seg.sharpe_ratio:.2f} | {seg.trade_count} | {seg.profit_factor:.2f} |"
            )
        lines.extend([
            "",
            "| Regime Aggregate | Segments | Avg Strategy Return | Avg Benchmark B&H | Worst MaxDD | Avg Sharpe | Total Trades |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ])
        for agg in aggregates:
            lines.append(
                f"| **{agg.regime}** | {agg.segment_count} | {agg.avg_strategy_return_pct:+.2f}% | "
                f"{agg.avg_benchmark_return_pct:+.2f}% | {agg.worst_max_drawdown_pct:.2f}% | "
                f"{agg.avg_sharpe_ratio:.2f} | {agg.total_trades} |"
            )
    else:
        lines.append("_Insufficient bars for regime segmentation._")

    feasibility_section_num = 5
    lines.extend([
        "",
        f"## {feasibility_section_num}. `minAmount` & Canary Capital Feasibility ({cfg.exchange.quote_currency})",
        "",
        f"| Capital ({cfg.exchange.quote_currency}) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |",
        "| --- | --- | --- | --- | --- |",
    ])
    min_viable_canary: Decimal | None = None
    for cap in cfg.backtest.canary_test_capitals_usdc:
        res = run_simulation(
            config=cfg,
            strategy=active_strategy,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            initial_capital_usdc=cap,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
            prepared_cache=active_prep_cache,
        )
        total_skipped = sum(res.skipped_min_notional.values())
        if (
            min_viable_canary is None
            and res.trade_count >= cfg.backtest.min_viable_canary_trades
            and total_skipped == 0
        ):
            min_viable_canary = cap
        lines.append(
            f"| ${cap} | {res.trade_count} | {total_skipped} | "
            f"{res.skipped_min_notional} | {res.total_return_pct:+.2f}% |"
        )

    lines.append("")
    if min_viable_canary is not None:
        lines.append(
            f"**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdc` "
            f"(zero `minAmount` skips): `${min_viable_canary}`."
        )
    else:
        lines.append(
            "**Note:** Some signals were skipped at all tested capitals; review per-symbol `minAmount` skips above."
        )

    report_file = Path(cfg.backtest.report_path)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Saved Stage 1 summary report -> {report_file}")

    trades_report_file = Path(cfg.backtest.trades_report_path)
    trades_report_file.parent.mkdir(parents=True, exist_ok=True)
    trades_report_file.write_text(
        format_trades_report(
            cfg=cfg,
            summary=baseline,
            market_rules=market_rules,
            start_dt=start_dt,
            end_dt=end_dt,
            generated_at=generated_at,
        ),
        encoding="utf-8",
    )
    print(f"Saved trade log report -> {trades_report_file}")
    return report_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Stage 1 backtest validation report.")
    parser.add_argument("--candles-dir", default=None, help="Override cached candles directory.")
    parser.add_argument("--watchlist", default=None, help="Comma-separated symbol watchlist override.")
    args = parser.parse_args()
    cfg = apply_cli_overrides(
        load_config(),
        candles_dir=args.candles_dir,
        watchlist_csv=args.watchlist,
    )
    run_full_stage1_report(cfg)


if __name__ == "__main__":
    main()
