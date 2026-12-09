"""Side-by-side strategy comparison, B&H benchmark, slippage stress test, and decision scorecard."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from adapters.base import Candle, MarketRules
from backtest.fetch_candles import load_cached_candles, load_cached_market_rules
from backtest.run_backtest import (
    BacktestSummary,
    PreparedStrategyCache,
    SimulationContext,
    apply_cli_overrides,
    build_simulation_context,
    compute_buy_and_hold_benchmark,
    format_timeframe_label,
    load_regime_candles_if_enabled,
    prepare_strategy_cache,
    resolve_aligned_start_bar,
    run_simulation,
)
from config import AgentConfig, ComparisonConfig, load_config, with_timeframe_preset
from core.strategies.base import TradingStrategy
from core.strategies.ichimoku import IchimokuStrategy
from core.strategies.registry import build_strategy


@dataclass(frozen=True)
class StrategyEvaluation:
    """Full-period and rolling-window evaluation for one strategy."""

    label: str
    summary: BacktestSummary
    oos_folds: tuple[BacktestSummary, ...]
    oos_avg_return_pct: Decimal
    oos_positive_folds: int
    oos_positive_ratio: Decimal
    oos_worst_dd_pct: Decimal


@dataclass(frozen=True)
class ScoredStrategy:
    """Strategy evaluation paired with its config-weighted composite score (0 to 100)."""

    evaluation: StrategyEvaluation
    composite_score: Decimal


def _normalize_metric(values: Sequence[Decimal]) -> list[Decimal]:
    """Min-max normalize a sequence of Decimals to [0, 100]."""
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi == lo:
        return [Decimal("50")] * len(values)
    span = hi - lo
    return [((v - lo) / span) * Decimal("100") for v in values]


def score_evaluations(
    evaluations: Sequence[StrategyEvaluation],
    cmp_cfg: ComparisonConfig,
) -> list[ScoredStrategy]:
    """Compute transparent config-weighted decision scores (0 to 100) and rank descending."""
    if not evaluations:
        return []

    ret_scores = _normalize_metric([e.summary.total_return_pct for e in evaluations])
    cal_scores = _normalize_metric([e.summary.calmar_ratio for e in evaluations])
    pf_scores = _normalize_metric(
        [min(e.summary.profit_factor, cmp_cfg.profit_factor_cap) for e in evaluations]
    )
    oos_ret_scores = _normalize_metric([e.oos_avg_return_pct for e in evaluations])
    oos_pos_scores = _normalize_metric([e.oos_positive_ratio for e in evaluations])

    scored: list[ScoredStrategy] = []
    for idx, ev in enumerate(evaluations):
        composite = (
            (ret_scores[idx] * cmp_cfg.weight_total_return)
            + (cal_scores[idx] * cmp_cfg.weight_calmar)
            + (pf_scores[idx] * cmp_cfg.weight_profit_factor)
            + (oos_ret_scores[idx] * cmp_cfg.weight_oos_avg_return)
            + (oos_pos_scores[idx] * cmp_cfg.weight_oos_positive_ratio)
        )
        scored.append(ScoredStrategy(evaluation=ev, composite_score=composite))

    return sorted(scored, key=lambda s: s.composite_score, reverse=True)


def evaluate_strategy_fairly(
    *,
    label: str,
    strategy: TradingStrategy,
    cfg: AgentConfig,
    candles_by_symbol: dict[str, list[Candle]],
    market_rules: dict[str, MarketRules],
    aligned_start_bar: int,
    total_bars: int,
    regime_candles_by_symbol: dict[str, list[Candle]] | None = None,
    sim_context: SimulationContext | None = None,
    prepared_cache: PreparedStrategyCache | None = None,
) -> StrategyEvaluation:
    """Evaluate a strategy over the exact aligned full window and identical rolling windows."""
    summary = run_simulation(
        config=cfg,
        strategy=strategy,
        candles_by_symbol=candles_by_symbol,
        market_rules=market_rules,
        initial_capital_usdc=cfg.backtest.initial_capital_usdc,
        start_bar_offset=aligned_start_bar,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_context,
        prepared_cache=prepared_cache,
    )

    oos_folds: list[BacktestSummary] = []
    cursor = aligned_start_bar + cfg.backtest.walk_forward_train_bars
    while cursor + cfg.backtest.walk_forward_test_bars <= total_bars:
        fold_end = cursor + cfg.backtest.walk_forward_test_bars
        oos_folds.append(
            run_simulation(
                config=cfg,
                strategy=strategy,
                candles_by_symbol=candles_by_symbol,
                market_rules=market_rules,
                initial_capital_usdc=cfg.backtest.initial_capital_usdc,
                start_bar_offset=cursor,
                end_bar_offset=fold_end,
                regime_candles_by_symbol=regime_candles_by_symbol,
                sim_context=sim_context,
                prepared_cache=prepared_cache,
            )
        )
        cursor += cfg.backtest.walk_forward_step_bars

    fold_count = len(oos_folds)
    oos_avg_ret = (
        sum((f.total_return_pct for f in oos_folds), Decimal("0")) / Decimal(fold_count)
        if fold_count
        else Decimal("0")
    )
    oos_pos = sum(1 for f in oos_folds if f.total_return_pct > Decimal("0"))
    oos_pos_ratio = (Decimal(oos_pos) / Decimal(fold_count)) if fold_count else Decimal("0")
    oos_worst_dd = max((f.max_drawdown_pct for f in oos_folds), default=Decimal("0"))

    return StrategyEvaluation(
        label=label,
        summary=summary,
        oos_folds=tuple(oos_folds),
        oos_avg_return_pct=oos_avg_ret,
        oos_positive_folds=oos_pos,
        oos_positive_ratio=oos_pos_ratio,
        oos_worst_dd_pct=oos_worst_dd,
    )


def run_strategy_comparison(
    config: AgentConfig | None = None,
    *,
    include_matrix: bool | None = None,
) -> Path:
    """Run apples-to-apples next-bar-open comparison across all configured strategies and presets."""
    cfg = config or load_config()
    run_matrix = cfg.comparison.enable_timeframe_matrix if include_matrix is None else include_matrix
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
    common_ts = sim_ctx.common_ts
    index_by_sym = sim_ctx.index_by_sym
    total_bars = len(common_ts)

    primary_strategies: list[tuple[str, TradingStrategy]] = [
        (name, build_strategy(cfg.strategy, name)) for name in cfg.comparison.strategies
    ]
    ichimoku_variants: list[tuple[str, TradingStrategy]] = [
        (
            f"ichimoku:{preset.label}",
            IchimokuStrategy(preset.params, cfg.strategy.common),
        )
        for preset in cfg.comparison.ichimoku_presets
    ]

    max_warmup = max(
        s.warmup_bars for _, s in (primary_strategies + ichimoku_variants)
    )
    aligned_start_bar = resolve_aligned_start_bar(
        cfg=cfg,
        common_ts=common_ts,
        index_by_sym=index_by_sym,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
        warmup_bars=max_warmup,
    )
    start_dt = datetime.fromtimestamp(common_ts[aligned_start_bar] / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    end_dt = datetime.fromtimestamp(common_ts[-1] / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    generated_at = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    bh = compute_buy_and_hold_benchmark(
        candles_by_symbol=candles_by_symbol,
        watchlist=cfg.exchange.watchlist,
        start_bar_offset=aligned_start_bar,
    )

    primary_prep: dict[str, PreparedStrategyCache] = {
        label: prepare_strategy_cache(
            config=cfg,
            strategy=strat,
            candles_by_symbol=candles_by_symbol,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
        )
        for label, strat in primary_strategies
    }
    primary_evals = [
        evaluate_strategy_fairly(
            label=label,
            strategy=strat,
            cfg=cfg,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            aligned_start_bar=aligned_start_bar,
            total_bars=total_bars,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
            prepared_cache=primary_prep[label],
        )
        for label, strat in primary_strategies
    ]
    primary_ranked = score_evaluations(primary_evals, cfg.comparison)

    variant_evals = [
        evaluate_strategy_fairly(
            label=label,
            strategy=strat,
            cfg=cfg,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            aligned_start_bar=aligned_start_bar,
            total_bars=total_bars,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
            prepared_cache=prepare_strategy_cache(
                config=cfg,
                strategy=strat,
                candles_by_symbol=candles_by_symbol,
                regime_candles_by_symbol=regime_candles_by_symbol,
                sim_context=sim_ctx,
            ),
        )
        for label, strat in ichimoku_variants
    ]
    variant_ranked = score_evaluations(variant_evals, cfg.comparison)

    gaps_detected = primary_evals[0].summary.candle_gaps_detected if primary_evals else 0
    timeframe_desc = format_timeframe_label(cfg)

    leader_gate_desc = (
        f"{cfg.strategy.common.leader_regime_symbol} Regime"
        if cfg.strategy.common.leader_regime_enabled
        else "Disabled"
    )
    lines: list[str] = [
        "# Trading Strategy Comparison Report",
        "",
        f"- **Generated:** {generated_at}",
        f"- **Timeframe:** {timeframe_desc}",
        f"- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation",
        f"- **Aligned Evaluation Window:** {start_dt} to {end_dt} ({total_bars - aligned_start_bar} bars, common warmup={aligned_start_bar}, candle gaps={gaps_detected})",
        f"- **Watchlist:** {', '.join(cfg.exchange.watchlist)}",
        f"- **Equal-Weight Buy & Hold Benchmark:** Return `{bh.basket_return_pct:+.2f}%`, MaxDD `{bh.basket_max_drawdown_pct:.2f}%`",
        f"- **Seed Capital:** `${cfg.backtest.initial_capital_usdc:.2f}` {cfg.exchange.quote_currency}",
        f"- **Cost Assumptions:** Taker fee `{cfg.backtest.taker_fee_pct * 100:.2f}%` + Slippage `{cfg.backtest.slippage_pct * 100:.2f}%` per leg",
        f"- **Shared Risk & Stop Rails:** Risk/Trade `{cfg.risk.risk_per_trade_pct * 100:.2f}%`, Max Asset `{cfg.risk.max_asset_notional_pct * 100:.0f}%`, Min Reserve `{cfg.risk.min_quote_reserve_pct * 100:.0f}%`, MaxPos `{cfg.risk.max_open_positions}`, MaxOpenRisk `{cfg.risk.max_total_open_risk_pct * 100:.2f}%`, DD Halt `{cfg.risk.max_drawdown_halt_pct * 100:.0f}%`, ATR `{cfg.strategy.common.atr_period}` x `{cfg.strategy.common.atr_stop_multiplier}`, Cooldown `{cfg.strategy.common.reentry_cooldown_bars}` bars, LeaderGate `{leader_gate_desc}`",
        f"- **Scorecard Weights:** Return `{cfg.comparison.weight_total_return}`, Calmar `{cfg.comparison.weight_calmar}`, PF `{cfg.comparison.weight_profit_factor}`, Rolling Avg Return `{cfg.comparison.weight_oos_avg_return}`, Rolling Positive Ratio `{cfg.comparison.weight_oos_positive_ratio}`",
        "",
        f"> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, `custom` was designed via Train-only analysis and validated on the untouched 30% Holdout, and `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, `ichimoku`, and `parabolic_sar` are evaluated on literature defaults. Always verify blind walk-forward performance in `{cfg.backtest.report_path}` and slippage sensitivity below.",
        "",
        "## 1. Head-to-Head Configured Strategies (Next-Bar-Open)",
        "",
        "| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Sharpe | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    print(f"=== Head-to-Head Configured Strategies (NextBarOpen, gaps={gaps_detected}, B&H={bh.basket_return_pct:+.2f}%) ===")
    for rank, item in enumerate(primary_ranked, start=1):
        ev = item.evaluation
        s = ev.summary
        print(
            f"  #{rank} {ev.label:<17} Score={item.composite_score:5.1f} | "
            f"Ret={s.total_return_pct:+6.2f}% | MaxDD={s.max_drawdown_pct:5.2f}% | "
            f"Sharpe={s.sharpe_ratio:4.2f} | PF={s.profit_factor:4.2f} | Trades={s.trade_count:3d} | "
            f"ExclTop3=${s.pnl_excl_top3_usdc:+6.2f} | CB(D/DD)={s.daily_halt_breaches}/{s.drawdown_halt_breaches} | "
            f"Roll={ev.oos_avg_return_pct:+5.2f}% ({ev.oos_positive_folds}/{len(ev.oos_folds)})"
        )
        lines.append(
            f"| {rank} | `{ev.label}` | **{item.composite_score:.1f}** | {s.total_return_pct:+.2f}% | "
            f"{s.cagr_pct:+.2f}% | {s.max_drawdown_pct:.2f}% | {s.calmar_ratio:.2f} | {s.sharpe_ratio:.2f} | {s.trade_count} | "
            f"{s.win_rate_pct:.1f}% | {s.profit_factor:.2f} | ${s.closed_pnl_usdc:+.2f} | "
            f"${s.pnl_excl_top3_usdc:+.2f} | {s.daily_halt_breaches}/{s.drawdown_halt_breaches} | "
            f"{ev.oos_avg_return_pct:+.2f}% ({ev.oos_positive_folds}/{len(ev.oos_folds)}) |"
        )
    lines.append(
        f"| B&H | `equal_weight_buy_hold` | N/A | {bh.basket_return_pct:+.2f}% | N/A | "
        f"{bh.basket_max_drawdown_pct:.2f}% | N/A | N/A | {len(cfg.exchange.watchlist)} | N/A | N/A | N/A | N/A | N/A | N/A |"
    )

    # Slippage Stress Test Table
    lines.extend([
        "",
        f"## 2. Slippage Sensitivity Stress Test (Fixed {cfg.backtest.taker_fee_pct * 100:.2f}% Taker Fee)",
        "",
        "| Strategy | "
        + " | ".join(f"Slip {s * 100:.1f}%/leg" for s in cfg.comparison.stress_slippage_levels)
        + " |",
        "| --- | " + " | ".join("---" for _ in cfg.comparison.stress_slippage_levels) + " |",
    ])
    print("\n=== Slippage Stress Test ===")
    for label, strat in primary_strategies:
        cols: list[str] = []
        for slip in cfg.comparison.stress_slippage_levels:
            stress_cfg = replace(cfg, backtest=replace(cfg.backtest, slippage_pct=slip))
            res = run_simulation(
                config=stress_cfg,
                strategy=strat,
                candles_by_symbol=candles_by_symbol,
                market_rules=market_rules,
                initial_capital_usdc=cfg.backtest.initial_capital_usdc,
                start_bar_offset=aligned_start_bar,
                regime_candles_by_symbol=regime_candles_by_symbol,
                sim_context=sim_ctx,
                prepared_cache=primary_prep[label],
            )
            cols.append(f"{res.total_return_pct:+.2f}% (PF {res.profit_factor:.2f})")
        print(f"  {label:<17} " + " | ".join(cols))
        lines.append(f"| `{label}` | " + " | ".join(cols) + " |")

    # Rolling 90-day fold comparison
    if primary_evals and primary_evals[0].oos_folds:
        lines.extend([
            "",
            f"## 3. Rolling {cfg.backtest.walk_forward_test_days}-Day Window Comparison",
            "",
        ])
        header = "| Window | Period (UTC) | " + " | ".join(f"`{ev.label}`" for ev in primary_evals) + " |"
        sep = "| --- | --- | " + " | ".join("---" for _ in primary_evals) + " |"
        lines.extend([header, sep])

        cursor = aligned_start_bar + cfg.backtest.walk_forward_train_bars
        for fold_idx in range(len(primary_evals[0].oos_folds)):
            fold_end = cursor + cfg.backtest.walk_forward_test_bars
            f_start = datetime.fromtimestamp(common_ts[cursor] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
            f_end = datetime.fromtimestamp(common_ts[fold_end - 1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
            cols = []
            for ev in primary_evals:
                f = ev.oos_folds[fold_idx]
                cols.append(f"{f.total_return_pct:+.2f}% (DD {f.max_drawdown_pct:.1f}%, {f.trade_count}t)")
            lines.append(f"| Fold {fold_idx + 1} | {f_start} to {f_end} | " + " | ".join(cols) + " |")
            cursor += cfg.backtest.walk_forward_step_bars

    # Ichimoku preset sensitivity comparison
    lines.extend([
        "",
        "## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)",
        "",
        "| Rank | Preset | Score | Total Return | MaxDD | Calmar | Sharpe | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for rank, item in enumerate(variant_ranked, start=1):
        ev = item.evaluation
        s = ev.summary
        lines.append(
            f"| {rank} | `{ev.label}` | {item.composite_score:.1f} | {s.total_return_pct:+.2f}% | "
            f"{s.max_drawdown_pct:.2f}% | {s.calmar_ratio:.2f} | {s.sharpe_ratio:.2f} | {s.trade_count} | "
            f"{s.win_rate_pct:.1f}% | {s.profit_factor:.2f} | ${s.pnl_excl_top3_usdc:+.2f} | "
            f"{ev.oos_avg_return_pct:+.2f}% ({ev.oos_positive_folds}/{len(ev.oos_folds)}) |"
        )

    if run_matrix:
        lines.extend([
            "",
            "## 5. Cross-Timeframe Robustness Matrix",
            "",
            "| Strategy | "
            + " | ".join(f"`{p.label}`" for p in cfg.comparison.timeframe_matrix)
            + " |",
            "| --- | " + " | ".join("---" for _ in cfg.comparison.timeframe_matrix) + " |",
        ])
        matrix_cells: dict[tuple[str, str], str] = {}
        for preset in cfg.comparison.timeframe_matrix:
            p_cfg = with_timeframe_preset(cfg, preset)
            p_candles = {
                sym: load_cached_candles(p_cfg.backtest.candles_dir, sym, p_cfg.exchange.candle_interval)
                for sym in p_cfg.exchange.watchlist
            }
            p_reg_candles = load_regime_candles_if_enabled(p_cfg)
            p_sim_ctx = build_simulation_context(
                config=p_cfg,
                candles_by_symbol=p_candles,
                regime_candles_by_symbol=p_reg_candles,
            )
            p_strats = [(name, build_strategy(p_cfg.strategy, name)) for name in p_cfg.comparison.strategies]
            p_max_warmup = max(s.warmup_bars for _, s in p_strats)
            p_start = resolve_aligned_start_bar(
                cfg=p_cfg,
                common_ts=p_sim_ctx.common_ts,
                index_by_sym=p_sim_ctx.index_by_sym,
                candles_by_symbol=p_candles,
                regime_candles_by_symbol=p_reg_candles,
                warmup_bars=p_max_warmup,
            )
            for s_label, s_obj in p_strats:
                s_prep = prepare_strategy_cache(
                    config=p_cfg,
                    strategy=s_obj,
                    candles_by_symbol=p_candles,
                    regime_candles_by_symbol=p_reg_candles,
                    sim_context=p_sim_ctx,
                )
                m_res = run_simulation(
                    config=p_cfg,
                    strategy=s_obj,
                    candles_by_symbol=p_candles,
                    market_rules=market_rules,
                    initial_capital_usdc=p_cfg.backtest.initial_capital_usdc,
                    start_bar_offset=p_start,
                    regime_candles_by_symbol=p_reg_candles,
                    sim_context=p_sim_ctx,
                    prepared_cache=s_prep,
                )
                matrix_cells[(s_label, preset.label)] = (
                    f"{m_res.total_return_pct:+.2f}% (DD {m_res.max_drawdown_pct:.1f}%, "
                    f"S {m_res.sharpe_ratio:.2f}, {m_res.trade_count}t)"
                )

        for s_label, _ in primary_strategies:
            row_cols = [matrix_cells[(s_label, p.label)] for p in cfg.comparison.timeframe_matrix]
            lines.append(f"| `{s_label}` | " + " | ".join(row_cols) + " |")

    decision_sec_num = 6 if run_matrix else 5
    winner = primary_ranked[0]
    lines.extend([
        "",
        f"## {decision_sec_num}. Decision Summary",
        "",
        f"- **Highest-Scoring Configured Strategy:** `{winner.evaluation.label}` "
        f"(Score `{winner.composite_score:.1f}/100`, Return `{winner.evaluation.summary.total_return_pct:+.2f}%`, "
        f"MaxDD `{winner.evaluation.summary.max_drawdown_pct:.2f}%`, Sharpe `{winner.evaluation.summary.sharpe_ratio:.2f}`, "
        f"PF `{winner.evaluation.summary.profit_factor:.2f}`).",
        f"- **Benchmark Context:** Equal-weight Buy & Hold across the {len(cfg.exchange.watchlist)} pairs returned `{bh.basket_return_pct:+.2f}%` "
        f"with `{bh.basket_max_drawdown_pct:.2f}%` MaxDD over the exact same window.",
        "- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.",
    ])

    report_file = Path(cfg.comparison.report_path)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nSaved strategy comparison report -> {report_file}")
    return report_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Stage 1 strategy comparison report.")
    parser.add_argument("--candles-dir", default=None, help="Override cached candles directory.")
    parser.add_argument("--watchlist", default=None, help="Comma-separated symbol watchlist override.")
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="Evaluate all comparison.timeframe_matrix presets in addition to the active timeframe.",
    )
    args = parser.parse_args()
    cfg = apply_cli_overrides(
        load_config(),
        candles_dir=args.candles_dir,
        watchlist_csv=args.watchlist,
    )
    run_strategy_comparison(cfg, include_matrix=(True if args.matrix else None))


if __name__ == "__main__":
    main()
