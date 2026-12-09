"""Anti-overfitting strategy parameter explorer (Train/Holdout split + L1 plateau + rolling WF)."""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from adapters.base import Candle, MarketRules

from backtest.fetch_candles import load_cached_candles, load_cached_market_rules
from backtest.run_backtest import (
    BacktestSummary,
    PreparedStrategyCache,
    apply_cli_overrides,
    build_simulation_context,
    compute_buy_and_hold_benchmark,
    format_timeframe_label,
    load_regime_candles_if_enabled,
    prepare_strategy_cache,
    resolve_aligned_start_bar,
    run_simulation,
)
from backtest.walk_forward import (
    EvaluatedCandidate,
    GridCandidate,
    WalkForwardSummary,
    build_grid_candidates,
    compute_point_score,
    l1_distance,
    run_rolling_walk_forward,
    score_plateau_candidates,
)
from config import AgentConfig, OptimizerConfig, load_config
from core.strategies.base import TradingStrategy
from core.strategies.registry import build_strategy


__all__ = [
    "EvaluatedCandidate",
    "GridCandidate",
    "HoldoutValidatedCandidate",
    "build_grid_candidates",
    "classify_holdout_verdict",
    "compute_point_score",
    "describe_holdout_significance_gaps",
    "l1_distance",
    "run_anti_overfitting_optimizer",
    "score_plateau_candidates",
]


@dataclass(frozen=True)
class HoldoutValidatedCandidate:
    """Train-selected plateau candidate paired with its single unseen Holdout evaluation."""

    evaluated: EvaluatedCandidate
    holdout: BacktestSummary
    verdict: str


@dataclass(frozen=True)
class _StrategyOptimizationOutput:
    """Picklable per-strategy optimization and walk-forward result for parallel workers."""

    strat_name: str
    console_line: str
    summary_line: str
    detailed_lines: tuple[str, ...]
    wf_summary: WalkForwardSummary | None
    toml_lines: tuple[str, ...]


def describe_holdout_significance_gaps(
    holdout: BacktestSummary,
    opt_cfg: OptimizerConfig,
) -> list[str]:
    """Return human-readable reasons why a positive Holdout fails sample-size or significance gates."""
    gaps: list[str] = []
    if holdout.trade_count < opt_cfg.min_holdout_trades:
        gaps.append(f"ho_trades<{opt_cfg.min_holdout_trades}")
    if holdout.sharpe_ratio < opt_cfg.min_holdout_sharpe:
        gaps.append(f"ho_sharpe<{opt_cfg.min_holdout_sharpe}")
    if (
        holdout.bootstrap_p_value is None
        or holdout.bootstrap_p_value > opt_cfg.max_bootstrap_p_value
    ):
        gaps.append(f"ho_p>{opt_cfg.max_bootstrap_p_value}")
    return gaps


def classify_holdout_verdict(
    ev: EvaluatedCandidate,
    holdout: BacktestSummary,
    holdout_bh_return_pct: Decimal,
    opt_cfg: OptimizerConfig,
) -> str:
    """Assign transparent generalization verdict (PASS, CAUTION, or FAIL)."""
    if not ev.eligible:
        return "FAIL (NO_ROBUST_PLATEAU)"
    if holdout.total_return_pct > Decimal("0") and holdout.profit_factor > Decimal("1"):
        if not describe_holdout_significance_gaps(holdout, opt_cfg):
            return "PASS"
        return "CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE)"
    if (
        holdout.total_return_pct > holdout_bh_return_pct
        and holdout.max_drawdown_pct <= opt_cfg.caution_max_holdout_drawdown_pct
    ):
        return "CAUTION (DEFENSIVE_ONLY)"
    return "FAIL (OOS_DEGRADATION)"


def _optimize_single_strategy(
    strat_name: str,
    cfg: AgentConfig,
    candles_by_symbol: dict[str, list[Candle]],
    regime_candles_by_symbol: dict[str, list[Candle]] | None,
    market_rules: dict[str, MarketRules],
    aligned_start: int,
    split_bar: int,
    total_bars: int,
    holdout_bh_return_pct: Decimal,
) -> _StrategyOptimizationOutput:
    """Run Train grid plateau selection, Holdout validation, and optional WF for one strategy."""
    opt = cfg.optimizer
    candidates = build_grid_candidates(strat_name, cfg)
    if not candidates:
        raise ValueError(f"Optimizer grid for {strat_name!r} produced zero valid candidates.")

    sim_ctx = build_simulation_context(
        config=cfg,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
    )
    prep_by_label: dict[str, PreparedStrategyCache] = {
        cand.label: prepare_strategy_cache(
            config=cfg,
            strategy=cand.strategy,
            candles_by_symbol=candles_by_symbol,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
        )
        for cand in candidates
    }
    raw_train: list[tuple[GridCandidate, BacktestSummary]] = []
    for cand in candidates:
        tr_res = run_simulation(
            config=cfg,
            strategy=cand.strategy,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            initial_capital_usdt=cfg.backtest.initial_capital_usdt,
            start_bar_offset=aligned_start,
            end_bar_offset=split_bar,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
            prepared_cache=prep_by_label[cand.label],
        )
        raw_train.append((cand, tr_res))

    ranked_train = score_plateau_candidates(raw_train, opt)
    prof_count = sum(1 for _, r in raw_train if r.total_return_pct > Decimal("0"))
    elig_count = sum(1 for e in ranked_train if e.eligible)

    base_strat = build_strategy(cfg.strategy, strat_name)
    base_prep = prepare_strategy_cache(
        config=cfg,
        strategy=base_strat,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
    )
    base_train = run_simulation(
        config=cfg,
        strategy=base_strat,
        candles_by_symbol=candles_by_symbol,
        market_rules=market_rules,
        initial_capital_usdt=cfg.backtest.initial_capital_usdt,
        start_bar_offset=aligned_start,
        end_bar_offset=split_bar,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
        prepared_cache=base_prep,
    )
    base_hold = run_simulation(
        config=cfg,
        strategy=base_strat,
        candles_by_symbol=candles_by_symbol,
        market_rules=market_rules,
        initial_capital_usdt=cfg.backtest.initial_capital_usdt,
        start_bar_offset=split_bar,
        end_bar_offset=total_bars,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
        prepared_cache=base_prep,
    )

    top_n = ranked_train[: opt.top_candidates_to_show]
    validated_top: list[HoldoutValidatedCandidate] = []
    for ev in top_n:
        h_res = run_simulation(
            config=cfg,
            strategy=ev.candidate.strategy,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            initial_capital_usdt=cfg.backtest.initial_capital_usdt,
            start_bar_offset=split_bar,
            end_bar_offset=total_bars,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
            prepared_cache=prep_by_label[ev.candidate.label],
        )
        verdict = classify_holdout_verdict(ev, h_res, holdout_bh_return_pct, opt)
        validated_top.append(HoldoutValidatedCandidate(evaluated=ev, holdout=h_res, verdict=verdict))

    best = validated_top[0]
    b_ev = best.evaluated
    b_tr = b_ev.train
    b_ho = best.holdout

    b_ho_p = f"{b_ho.bootstrap_p_value:.3f}" if b_ho.bootstrap_p_value is not None else "N/A"
    console_line = (
        f"  {strat_name:<17} GridProf={prof_count:2d}/{len(candidates):2d} (Elig={elig_count:2d}) | "
        f"BaseHold={base_hold.total_return_pct:+6.2f}% | "
        f"TopPlateau=[{b_ev.candidate.label}] "
        f"Train={b_tr.total_return_pct:+6.2f}%(PF={b_tr.profit_factor:.2f}) -> "
        f"Holdout={b_ho.total_return_pct:+6.2f}%(DD={b_ho.max_drawdown_pct:5.2f}%,PF={b_ho.profit_factor:.2f},S={b_ho.sharpe_ratio:.2f},p={b_ho_p}) | {best.verdict}"
    )
    summary_line = (
        f"| `{strat_name}` | {prof_count}/{len(candidates)} ({elig_count} robust) | "
        f"{base_hold.total_return_pct:+.2f}% (DD {base_hold.max_drawdown_pct:.1f}%) | "
        f"`{b_ev.candidate.label}` | "
        f"{b_tr.total_return_pct:+.2f}% / {b_tr.max_drawdown_pct:.1f}% / {b_tr.profit_factor:.2f} | "
        f"{b_ho.total_return_pct:+.2f}% / {b_ho.max_drawdown_pct:.1f}% / {b_ho.profit_factor:.2f} / {b_ho.sharpe_ratio:.2f} / {b_ho_p} / ${b_ho.pnl_excl_top3_usdt:+.2f} | "
        f"**{best.verdict}** |"
    )

    base_ho_p = f"{base_hold.bootstrap_p_value:.3f}" if base_hold.bootstrap_p_value is not None else "N/A"
    detailed_lines: list[str] = [
        "",
        f"### `{strat_name}` (Grid: {len(candidates)} variants, {prof_count} profitable on Train, {elig_count} passed all guardrails)",
        "",
        "| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |",
        "| --- | --- | --- | --- | --- | --- |",
        f"| *Current Config* | N/A | N/A | {base_train.total_return_pct:+.2f}% ({base_train.max_drawdown_pct:.1f}%, PF {base_train.profit_factor:.2f}, {base_train.trade_count}t) | "
        f"{base_hold.total_return_pct:+.2f}% ({base_hold.max_drawdown_pct:.1f}%, PF {base_hold.profit_factor:.2f}, S {base_hold.sharpe_ratio:.2f}, p={base_ho_p}, {base_hold.trade_count}t, ${base_hold.pnl_excl_top3_usdt:+.2f}) | BASELINE |",
    ]
    for item in validated_top:
        ev = item.evaluated
        tr = ev.train
        ho = item.holdout
        ho_p = f"{ho.bootstrap_p_value:.3f}" if ho.bootstrap_p_value is not None else "N/A"
        if not ev.eligible:
            status_note = f"{item.verdict} ({', '.join(ev.ineligible_reasons)})"
        elif item.verdict == "CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE)":
            sig_gaps = describe_holdout_significance_gaps(ho, opt)
            status_note = f"{item.verdict} ({', '.join(sig_gaps)})"
        else:
            status_note = item.verdict
        detailed_lines.append(
            f"| `{ev.candidate.label}` | {ev.plateau_score:.2f} | {ev.neighbor_profitable_ratio * 100:.0f}% ({ev.neighbor_count}) | "
            f"{tr.total_return_pct:+.2f}% ({tr.max_drawdown_pct:.1f}%, PF {tr.profit_factor:.2f}, {tr.trade_count}t) | "
            f"{ho.total_return_pct:+.2f}% ({ho.max_drawdown_pct:.1f}%, PF {ho.profit_factor:.2f}, S {ho.sharpe_ratio:.2f}, p={ho_p}, {ho.trade_count}t, ${ho.pnl_excl_top3_usdt:+.2f}) | "
            f"{status_note} |"
        )

    wf_summary: WalkForwardSummary | None = None
    if opt.walk_forward_enabled:
        wf_summary = run_rolling_walk_forward(
            cfg=cfg,
            strategy_name=strat_name,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            common_ts=sim_ctx.common_ts,
            aligned_start=aligned_start,
            regime_candles_by_symbol=regime_candles_by_symbol,
            candidates=candidates,
            sim_context=sim_ctx,
            prepared_by_label=prep_by_label,
            baseline_prepared=base_prep,
        )

    toml_lines: list[str] = []
    if best.verdict.startswith("PASS") or best.verdict.startswith("CAUTION"):
        toml_lines = [
            f"### `{strat_name}` ({best.verdict})",
            "",
            "```toml",
            b_ev.candidate.toml_snippet,
            "```",
            "",
        ]

    return _StrategyOptimizationOutput(
        strat_name=strat_name,
        console_line=console_line,
        summary_line=summary_line,
        detailed_lines=tuple(detailed_lines),
        wf_summary=wf_summary,
        toml_lines=tuple(toml_lines),
    )


def run_anti_overfitting_optimizer(config: AgentConfig | None = None) -> Path:
    """Run strict Train/Holdout plateau optimization across all configured strategies."""
    cfg = config or load_config()
    opt = cfg.optimizer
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

    grids_by_strat: dict[str, list[GridCandidate]] = {
        name: build_grid_candidates(name, cfg) for name in opt.strategies
    }
    baselines_by_strat: dict[str, TradingStrategy] = {
        name: build_strategy(cfg.strategy, name) for name in opt.strategies
    }

    all_warmups = [s.warmup_bars for s in baselines_by_strat.values()]
    for candidates in grids_by_strat.values():
        all_warmups.extend(c.strategy.warmup_bars for c in candidates)
    max_warmup = max(all_warmups)
    aligned_start = resolve_aligned_start_bar(
        cfg=cfg,
        common_ts=common_ts,
        index_by_sym=index_by_sym,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
        warmup_bars=max_warmup,
    )

    usable_bars = total_bars - aligned_start
    if usable_bars < 2:
        raise ValueError(
            f"Insufficient usable bars ({usable_bars}) after aligned_start={aligned_start} for Train/Holdout split."
        )
    split_bar = aligned_start + int(Decimal(usable_bars) * opt.train_ratio)
    if not (aligned_start < split_bar < total_bars):
        raise ValueError(
            f"Invalid Train/Holdout split_bar={split_bar} for aligned_start={aligned_start}, total_bars={total_bars}."
        )

    train_start_dt = datetime.fromtimestamp(common_ts[aligned_start] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    train_end_dt = datetime.fromtimestamp(common_ts[split_bar - 1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    hold_start_dt = datetime.fromtimestamp(common_ts[split_bar] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    hold_end_dt = datetime.fromtimestamp(common_ts[-1] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
    generated_at = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    train_bh = compute_buy_and_hold_benchmark(
        candles_by_symbol=candles_by_symbol,
        watchlist=cfg.exchange.watchlist,
        start_bar_offset=aligned_start,
        end_bar_offset=split_bar,
    )
    holdout_bh = compute_buy_and_hold_benchmark(
        candles_by_symbol=candles_by_symbol,
        watchlist=cfg.exchange.watchlist,
        start_bar_offset=split_bar,
        end_bar_offset=total_bars,
    )

    timeframe_desc = format_timeframe_label(cfg)

    lines: list[str] = [
        "# Anti-Overfitting Strategy Optimization Report",
        "",
        f"- **Generated:** {generated_at}",
        f"- **Timeframe:** {timeframe_desc}",
        f"- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation",
        f"- **Train Window ({opt.train_ratio * 100:.0f}%):** `{train_start_dt}` to `{train_end_dt}` ({split_bar - aligned_start} bars) | Equal-Weight B&H: `{train_bh.basket_return_pct:+.2f}%` (MaxDD `{train_bh.basket_max_drawdown_pct:.2f}%`)",
        f"- **Untouched Holdout Window ({(Decimal('1') - opt.train_ratio) * 100:.0f}%):** `{hold_start_dt}` to `{hold_end_dt}` ({total_bars - split_bar} bars) | Equal-Weight B&H: `{holdout_bh.basket_return_pct:+.2f}%` (MaxDD `{holdout_bh.basket_max_drawdown_pct:.2f}%`)",
        f"- **Anti-Overfitting Guardrails:** `min_train_trades >= {opt.min_train_trades}`, `max_train_drawdown <= {opt.max_train_drawdown_pct}%`, `neighbor_profitable_ratio >= {opt.min_neighbor_profitable_ratio:.0%}`, `min_holdout_trades >= {opt.min_holdout_trades}`, `min_holdout_sharpe >= {opt.min_holdout_sharpe}`, `max_bootstrap_p_value <= {opt.max_bootstrap_p_value}`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).",
        "- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.",
        "",
        "## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)",
        "",
        "| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / Sharpe / p-val / ExclTop3 | Verdict |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]

    detailed_sections: list[str] = []
    wf_summaries: list[WalkForwardSummary] = []
    toml_recommendations: list[str] = []

    print(
        f"=== Anti-Overfitting Optimizer (Train {train_start_dt}..{train_end_dt} B&H {train_bh.basket_return_pct:+.2f}% | "
        f"Holdout {hold_start_dt}..{hold_end_dt} B&H {holdout_bh.basket_return_pct:+.2f}%) ===",
        flush=True,
    )

    strategy_outputs: list[_StrategyOptimizationOutput] = []
    worker_count = min(opt.max_workers, len(opt.strategies))
    if worker_count > 1:
        try:
            with ProcessPoolExecutor(max_workers=worker_count) as pool:
                futures = [
                    pool.submit(
                        _optimize_single_strategy,
                        strat_name,
                        cfg,
                        candles_by_symbol,
                        regime_candles_by_symbol,
                        market_rules,
                        aligned_start,
                        split_bar,
                        total_bars,
                        holdout_bh.basket_return_pct,
                    )
                    for strat_name in opt.strategies
                ]
                for fut in futures:
                    out = fut.result()
                    strategy_outputs.append(out)
                    print(out.console_line, flush=True)
        except (PermissionError, OSError) as exc:
            print(f"Multiprocessing unavailable ({exc}); falling back to sequential execution.", flush=True)
            strategy_outputs.clear()

    if not strategy_outputs:
        for strat_name in opt.strategies:
            out = _optimize_single_strategy(
                strat_name,
                cfg,
                candles_by_symbol,
                regime_candles_by_symbol,
                market_rules,
                aligned_start,
                split_bar,
                total_bars,
                holdout_bh.basket_return_pct,
            )
            strategy_outputs.append(out)
            print(out.console_line, flush=True)

    for out in strategy_outputs:
        lines.append(out.summary_line)
        detailed_sections.extend(out.detailed_lines)
        if out.wf_summary is not None:
            wf_summaries.append(out.wf_summary)
        toml_recommendations.extend(out.toml_lines)

    lines.extend([
        "",
        "## 2. Per-Strategy Top Plateau Candidates vs. Current Config",
        *detailed_sections,
    ])

    if opt.walk_forward_enabled:
        lines.extend([
            "",
            f"## 3. Strategy-Agnostic Walk-Forward Summary ({opt.walk_forward_mode.capitalize()}, "
            f"{cfg.backtest.walk_forward_train_days}d Train -> {cfg.backtest.walk_forward_test_days}d Test, "
            f"Min Train Trades={opt.walk_forward_min_train_trades})",
            "",
            "| Strategy | Folds | Positive Folds | Compounded Blind OOS | Avg OOS Sharpe | Worst Fold MaxDD | Fallbacks | WF Gate |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ])
        for wf in wf_summaries:
            n_folds = len(wf.folds)
            wf_pass = (
                n_folds >= opt.walk_forward_min_folds
                and wf.positive_fold_ratio >= opt.walk_forward_min_positive_fold_ratio
                and wf.compounded_oos_return_pct > Decimal("0")
            )
            gate_label = "PASS" if wf_pass else "CAUTION"
            lines.append(
                f"| `{wf.strategy_name}` | {n_folds} | {wf.positive_folds}/{n_folds} ({wf.positive_fold_ratio * 100:.0f}%) | "
                f"{wf.compounded_oos_return_pct:+.2f}% | {wf.avg_oos_sharpe:.2f} | {wf.worst_oos_dd_pct:.2f}% | "
                f"{wf.fallback_count} | **{gate_label}** |"
            )

    toml_sec_num = 4 if opt.walk_forward_enabled else 3
    lines.extend([
        "",
        f"## {toml_sec_num}. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)",
        "",
    ])
    if toml_recommendations:
        lines.extend(toml_recommendations)
    else:
        lines.append(
            "No strategy produced a parameter plateau that passed both Train guardrails and Holdout checks. "
            "Keep conservative literature defaults rather than tuning further."
        )

    report_file = Path(opt.report_path)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nSaved anti-overfitting optimization report -> {report_file}")
    return report_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Run anti-overfitting Train/Holdout and walk-forward optimizer.")
    parser.add_argument("--candles-dir", default=None, help="Override cached candles directory.")
    parser.add_argument("--watchlist", default=None, help="Comma-separated symbol watchlist override.")
    args = parser.parse_args()
    cfg = apply_cli_overrides(
        load_config(),
        candles_dir=args.candles_dir,
        watchlist_csv=args.watchlist,
    )
    run_anti_overfitting_optimizer(cfg)


if __name__ == "__main__":
    main()
