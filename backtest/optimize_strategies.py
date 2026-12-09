"""Anti-overfitting strategy parameter explorer (Train/Holdout split + L1 plateau stability)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from backtest.fetch_candles import load_cached_candles, load_cached_market_rules
from backtest.run_backtest import (
    BacktestSummary,
    align_candles,
    compute_buy_and_hold_benchmark,
    format_timeframe_label,
    load_regime_candles_if_enabled,
    resolve_aligned_start_bar,
    run_simulation,
)
from config import (
    AgentConfig,
    CustomStrategyConfig,
    DonchianEmaConfig,
    DualEmaAdxConfig,
    IchimokuConfig,
    KeltnerBreakoutConfig,
    OptimizerConfig,
    SupertrendRsiConfig,
    load_config,
)
from core.strategies.base import TradingStrategy
from core.strategies.custom import CustomStrategy
from core.strategies.donchian_ema import DonchianEmaStrategy
from core.strategies.dual_ema_adx import DualEmaAdxStrategy
from core.strategies.ichimoku import IchimokuStrategy
from core.strategies.keltner_breakout import KeltnerBreakoutStrategy
from core.strategies.registry import build_strategy
from core.strategies.supertrend_rsi import SupertrendRsiStrategy


@dataclass(frozen=True)
class GridCandidate:
    """One discrete point in a strategy's coarse parameter grid."""

    strategy_name: str
    label: str
    coords: tuple[int, ...]
    strategy: TradingStrategy
    toml_snippet: str


@dataclass(frozen=True)
class EvaluatedCandidate:
    """Grid candidate evaluated on the Train window with L1 neighbor plateau stability."""

    candidate: GridCandidate
    train: BacktestSummary
    point_score: Decimal
    plateau_score: Decimal
    neighbor_count: int
    neighbor_profitable_ratio: Decimal
    eligible: bool
    ineligible_reasons: tuple[str, ...]


@dataclass(frozen=True)
class HoldoutValidatedCandidate:
    """Train-selected plateau candidate paired with its single unseen Holdout evaluation."""

    evaluated: EvaluatedCandidate
    holdout: BacktestSummary
    verdict: str


def compute_point_score(summary: BacktestSummary, opt_cfg: OptimizerConfig) -> Decimal:
    """Risk-adjusted Train score combining bounded Calmar Ratio and Profit Factor edge."""
    clamped_calmar = max(
        opt_cfg.calmar_score_min,
        min(opt_cfg.calmar_score_max, summary.calmar_ratio),
    )
    clamped_pf = max(
        Decimal("0"),
        min(opt_cfg.profit_factor_score_max, summary.profit_factor),
    )
    return clamped_calmar + (clamped_pf - Decimal("1"))


def l1_distance(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    """Manhattan distance between two grid index coordinate tuples."""
    return sum(abs(x - y) for x, y in zip(a, b, strict=True))


def score_plateau_candidates(
    raw_results: Sequence[tuple[GridCandidate, BacktestSummary]],
    opt_cfg: OptimizerConfig,
) -> list[EvaluatedCandidate]:
    """Rank candidates by L1-neighbor plateau stability rather than isolated single-point peaks."""
    point_scores = [compute_point_score(summary, opt_cfg) for _, summary in raw_results]

    evaluated: list[EvaluatedCandidate] = []
    for idx, (cand, summary) in enumerate(raw_results):
        neighbor_indices = [
            j for j, (other, _) in enumerate(raw_results) if l1_distance(cand.coords, other.coords) <= 1
        ]
        n_count = len(neighbor_indices)
        n_profitable = sum(
            1 for j in neighbor_indices if raw_results[j][1].total_return_pct > Decimal("0")
        )
        n_prof_ratio = Decimal(n_profitable) / Decimal(n_count) if n_count else Decimal("0")
        p_score = sum((point_scores[j] for j in neighbor_indices), Decimal("0")) / Decimal(n_count)

        reasons: list[str] = []
        if summary.trade_count < opt_cfg.min_train_trades:
            reasons.append(f"trades<{opt_cfg.min_train_trades}")
        if summary.max_drawdown_pct > opt_cfg.max_train_drawdown_pct:
            reasons.append(f"dd>{opt_cfg.max_train_drawdown_pct}%")
        if n_prof_ratio < opt_cfg.min_neighbor_profitable_ratio:
            reasons.append(f"nbr_prof<{opt_cfg.min_neighbor_profitable_ratio:.0%}")
        if summary.total_return_pct <= Decimal("0"):
            reasons.append("train_return<=0")

        evaluated.append(
            EvaluatedCandidate(
                candidate=cand,
                train=summary,
                point_score=point_scores[idx],
                plateau_score=p_score,
                neighbor_count=n_count,
                neighbor_profitable_ratio=n_prof_ratio,
                eligible=(len(reasons) == 0),
                ineligible_reasons=tuple(reasons),
            )
        )

    # Sort eligible plateaus first by plateau_score descending, then point_score descending
    return sorted(
        evaluated,
        key=lambda e: (e.eligible, e.plateau_score, e.point_score),
        reverse=True,
    )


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
        return "PASS"
    if (
        holdout.total_return_pct > holdout_bh_return_pct
        and holdout.max_drawdown_pct <= opt_cfg.caution_max_holdout_drawdown_pct
    ):
        return "CAUTION (DEFENSIVE_ONLY)"
    return "FAIL (OOS_DEGRADATION)"


def build_grid_candidates(strategy_name: str, cfg: AgentConfig) -> list[GridCandidate]:
    """Generate all coarse grid candidates for a given strategy from agent_config.toml."""
    common = cfg.strategy.common
    opt = cfg.optimizer
    out: list[GridCandidate] = []

    if strategy_name == "donchian_ema":
        g = opt.donchian_ema
        for i_ema, ema_p in enumerate(g.ema_periods):
            for i_ent, ent_lb in enumerate(g.entry_lookbacks):
                for i_ext, ext_lb in enumerate(g.exit_lookbacks):
                    if ext_lb >= ent_lb:
                        continue
                    params = DonchianEmaConfig(
                        ema_period=ema_p,
                        donchian_entry_lookback=ent_lb,
                        donchian_exit_lookback=ext_lb,
                    )
                    toml = (
                        "[strategy.donchian_ema]\n"
                        f"ema_period = {ema_p}\n"
                        f"donchian_entry_lookback = {ent_lb}\n"
                        f"donchian_exit_lookback = {ext_lb}"
                    )
                    out.append(
                        GridCandidate(
                            strategy_name=strategy_name,
                            label=f"ema={ema_p}, ent={ent_lb}, ext={ext_lb}",
                            coords=(i_ema, i_ent, i_ext),
                            strategy=DonchianEmaStrategy(params, common),
                            toml_snippet=toml,
                        )
                    )
        return out

    if strategy_name == "keltner_breakout":
        g = opt.keltner_breakout
        ch_atr = cfg.strategy.keltner_breakout.channel_atr_period
        for i_t, t_ema in enumerate(g.trend_ema_periods):
            for i_c, c_ema in enumerate(g.channel_ema_periods):
                for i_u, u_mult in enumerate(g.upper_atr_multipliers):
                    for i_e, e_mult in enumerate(g.exit_atr_multipliers):
                        params = KeltnerBreakoutConfig(
                            trend_ema_period=t_ema,
                            channel_ema_period=c_ema,
                            channel_atr_period=ch_atr,
                            upper_atr_multiplier=u_mult,
                            exit_atr_multiplier=e_mult,
                        )
                        toml = (
                            "[strategy.keltner_breakout]\n"
                            f"trend_ema_period = {t_ema}\n"
                            f"channel_ema_period = {c_ema}\n"
                            f"channel_atr_period = {ch_atr}\n"
                            f'upper_atr_multiplier = "{u_mult}"\n'
                            f'exit_atr_multiplier = "{e_mult}"'
                        )
                        out.append(
                            GridCandidate(
                                strategy_name=strategy_name,
                                label=f"t_ema={t_ema}, c_ema={c_ema}, up={u_mult}, ex={e_mult}",
                                coords=(i_t, i_c, i_u, i_e),
                                strategy=KeltnerBreakoutStrategy(params, common),
                                toml_snippet=toml,
                            )
                        )
        return out

    if strategy_name == "supertrend_rsi":
        g = opt.supertrend_rsi
        rsi_p = cfg.strategy.supertrend_rsi.rsi_period
        fresh = cfg.strategy.supertrend_rsi.require_fresh_flip
        for i_t, t_ema in enumerate(g.trend_ema_periods):
            for i_a, st_atr in enumerate(g.st_atr_periods):
                for i_m, st_mult in enumerate(g.st_multipliers):
                    for i_rmin, r_min in enumerate(g.rsi_mins):
                        for i_rmax, r_max in enumerate(g.rsi_maxs):
                            if r_min >= r_max:
                                continue
                            params = SupertrendRsiConfig(
                                trend_ema_period=t_ema,
                                st_atr_period=st_atr,
                                st_multiplier=st_mult,
                                rsi_period=rsi_p,
                                rsi_min=r_min,
                                rsi_max=r_max,
                                require_fresh_flip=fresh,
                            )
                            toml = (
                                "[strategy.supertrend_rsi]\n"
                                f"trend_ema_period = {t_ema}\n"
                                f"st_atr_period = {st_atr}\n"
                                f'st_multiplier = "{st_mult}"\n'
                                f"rsi_period = {rsi_p}\n"
                                f'rsi_min = "{r_min}"\n'
                                f'rsi_max = "{r_max}"\n'
                                f"require_fresh_flip = {'true' if fresh else 'false'}"
                            )
                            out.append(
                                GridCandidate(
                                    strategy_name=strategy_name,
                                    label=f"t_ema={t_ema}, st={st_atr}x{st_mult}, rsi={r_min}-{r_max}",
                                    coords=(i_t, i_a, i_m, i_rmin, i_rmax),
                                    strategy=SupertrendRsiStrategy(params, common),
                                    toml_snippet=toml,
                                )
                            )
        return out

    if strategy_name == "dual_ema_adx":
        g = opt.dual_ema_adx
        adx_p = cfg.strategy.dual_ema_adx.adx_period
        fresh = cfg.strategy.dual_ema_adx.require_fresh_signal
        for i_t, t_ema in enumerate(g.trend_ema_periods):
            for i_f, f_ema in enumerate(g.fast_ema_periods):
                for i_s, s_ema in enumerate(g.slow_ema_periods):
                    if f_ema >= s_ema:
                        continue
                    for i_adx, adx_th in enumerate(g.adx_thresholds):
                        params = DualEmaAdxConfig(
                            trend_ema_period=t_ema,
                            fast_ema_period=f_ema,
                            slow_ema_period=s_ema,
                            adx_period=adx_p,
                            adx_threshold=adx_th,
                            require_fresh_signal=fresh,
                        )
                        toml = (
                            "[strategy.dual_ema_adx]\n"
                            f"trend_ema_period = {t_ema}\n"
                            f"fast_ema_period = {f_ema}\n"
                            f"slow_ema_period = {s_ema}\n"
                            f"adx_period = {adx_p}\n"
                            f'adx_threshold = "{adx_th}"\n'
                            f"require_fresh_signal = {'true' if fresh else 'false'}"
                        )
                        out.append(
                            GridCandidate(
                                strategy_name=strategy_name,
                                label=f"t_ema={t_ema}, ema={f_ema}/{s_ema}, adx>={adx_th}",
                                coords=(i_t, i_f, i_s, i_adx),
                                strategy=DualEmaAdxStrategy(params, common),
                                toml_snippet=toml,
                            )
                        )
        return out

    if strategy_name == "ichimoku":
        g = opt.ichimoku
        for i_ps, ps in enumerate(g.period_sets):
            for i_fk, fk in enumerate(g.require_bullish_future_kumo):
                for i_ch, ch in enumerate(g.require_chikou_above_price):
                    for i_ex, ex_mode in enumerate(g.exit_modes):
                        params = IchimokuConfig(
                            tenkan_period=ps.tenkan_period,
                            kijun_period=ps.kijun_period,
                            senkou_b_period=ps.senkou_b_period,
                            displacement=ps.displacement,
                            require_bullish_future_kumo=fk,
                            require_chikou_above_price=ch,
                            exit_mode=ex_mode,
                        )
                        toml = (
                            "[strategy.ichimoku]\n"
                            f"tenkan_period = {ps.tenkan_period}\n"
                            f"kijun_period = {ps.kijun_period}\n"
                            f"senkou_b_period = {ps.senkou_b_period}\n"
                            f"displacement = {ps.displacement}\n"
                            f"require_bullish_future_kumo = {'true' if fk else 'false'}\n"
                            f"require_chikou_above_price = {'true' if ch else 'false'}\n"
                            f'exit_mode = "{ex_mode}"'
                        )
                        out.append(
                            GridCandidate(
                                strategy_name=strategy_name,
                                label=f"{ps.label}, fk={int(fk)}, ch={int(ch)}, ex={ex_mode}",
                                coords=(i_ps, i_fk, i_ch, i_ex),
                                strategy=IchimokuStrategy(params, common),
                                toml_snippet=toml,
                            )
                        )
        return out

    if strategy_name == "custom":
        g = opt.custom
        base = cfg.strategy.custom
        for i_t, t_ema in enumerate(g.trend_ema_periods):
            for i_m, st_mult in enumerate(g.st_multipliers):
                for i_a, adx_min in enumerate(g.adx_mins):
                    for i_tr, trail_mult in enumerate(g.trail_atr_multipliers):
                        params = CustomStrategyConfig(
                            trend_ema_period=t_ema,
                            st_atr_period=base.st_atr_period,
                            st_multiplier=st_mult,
                            rsi_period=base.rsi_period,
                            rsi_min=base.rsi_min,
                            rsi_max=base.rsi_max,
                            adx_period=base.adx_period,
                            adx_min=adx_min,
                            require_di_bullish=base.require_di_bullish,
                            require_fresh_flip=base.require_fresh_flip,
                            trail_atr_multiplier=trail_mult,
                            trail_step1_r=base.trail_step1_r,
                            trail_step1_atr_multiplier=base.trail_step1_atr_multiplier,
                            trail_step2_r=base.trail_step2_r,
                            trail_step2_atr_multiplier=base.trail_step2_atr_multiplier,
                        )
                        toml = (
                            "[strategy.custom]\n"
                            f"trend_ema_period = {t_ema}\n"
                            f"st_atr_period = {base.st_atr_period}\n"
                            f'st_multiplier = "{st_mult}"\n'
                            f"rsi_period = {base.rsi_period}\n"
                            f'rsi_min = "{base.rsi_min}"\n'
                            f'rsi_max = "{base.rsi_max}"\n'
                            f"adx_period = {base.adx_period}\n"
                            f'adx_min = "{adx_min}"\n'
                            f"require_di_bullish = {'true' if base.require_di_bullish else 'false'}\n"
                            f"require_fresh_flip = {'true' if base.require_fresh_flip else 'false'}\n"
                            f'trail_atr_multiplier = "{trail_mult}"\n'
                            f'trail_step1_r = "{base.trail_step1_r}"\n'
                            f'trail_step1_atr_multiplier = "{base.trail_step1_atr_multiplier}"\n'
                            f'trail_step2_r = "{base.trail_step2_r}"\n'
                            f'trail_step2_atr_multiplier = "{base.trail_step2_atr_multiplier}"'
                        )
                        out.append(
                            GridCandidate(
                                strategy_name=strategy_name,
                                label=f"t_ema={t_ema}, st={st_mult}, adx>={adx_min}, trail={trail_mult}",
                                coords=(i_t, i_m, i_a, i_tr),
                                strategy=CustomStrategy(params, common),
                                toml_snippet=toml,
                            )
                        )
        return out

    raise ValueError(f"Unsupported optimizer strategy: {strategy_name!r}")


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
    common_ts, index_by_sym = align_candles(candles_by_symbol)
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
        f"- **Anti-Overfitting Guardrails:** `min_train_trades >= {opt.min_train_trades}`, `max_train_drawdown <= {opt.max_train_drawdown_pct}%`, `neighbor_profitable_ratio >= {opt.min_neighbor_profitable_ratio:.0%}`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).",
        "- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.",
        "",
        "## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)",
        "",
        "| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / ExclTop3 | Verdict |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]

    detailed_sections: list[str] = []
    toml_recommendations: list[str] = []

    print(
        f"=== Anti-Overfitting Optimizer (Train {train_start_dt}..{train_end_dt} B&H {train_bh.basket_return_pct:+.2f}% | "
        f"Holdout {hold_start_dt}..{hold_end_dt} B&H {holdout_bh.basket_return_pct:+.2f}%) ==="
    )

    for strat_name in opt.strategies:
        candidates = grids_by_strat[strat_name]
        if not candidates:
            raise ValueError(f"Optimizer grid for {strat_name!r} produced zero valid candidates.")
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
            )
            raw_train.append((cand, tr_res))

        ranked_train = score_plateau_candidates(raw_train, opt)
        prof_count = sum(1 for _, r in raw_train if r.total_return_pct > Decimal("0"))
        elig_count = sum(1 for e in ranked_train if e.eligible)

        # Evaluate current configured baseline on Train and Holdout for direct comparison
        base_strat = baselines_by_strat[strat_name]
        base_train = run_simulation(
            config=cfg,
            strategy=base_strat,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            initial_capital_usdt=cfg.backtest.initial_capital_usdt,
            start_bar_offset=aligned_start,
            end_bar_offset=split_bar,
            regime_candles_by_symbol=regime_candles_by_symbol,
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
        )

        # Evaluate ONLY the top N Train-selected plateau candidates once on the untouched Holdout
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
            )
            verdict = classify_holdout_verdict(ev, h_res, holdout_bh.basket_return_pct, opt)
            validated_top.append(HoldoutValidatedCandidate(evaluated=ev, holdout=h_res, verdict=verdict))

        best = validated_top[0]
        b_ev = best.evaluated
        b_tr = b_ev.train
        b_ho = best.holdout

        print(
            f"  {strat_name:<17} GridProf={prof_count:2d}/{len(candidates):2d} (Elig={elig_count:2d}) | "
            f"BaseHold={base_hold.total_return_pct:+6.2f}% | "
            f"TopPlateau=[{b_ev.candidate.label}] "
            f"Train={b_tr.total_return_pct:+6.2f}%(PF={b_tr.profit_factor:.2f}) -> "
            f"Holdout={b_ho.total_return_pct:+6.2f}%(DD={b_ho.max_drawdown_pct:5.2f}%,PF={b_ho.profit_factor:.2f}) | {best.verdict}"
        )

        lines.append(
            f"| `{strat_name}` | {prof_count}/{len(candidates)} ({elig_count} robust) | "
            f"{base_hold.total_return_pct:+.2f}% (DD {base_hold.max_drawdown_pct:.1f}%) | "
            f"`{b_ev.candidate.label}` | "
            f"{b_tr.total_return_pct:+.2f}% / {b_tr.max_drawdown_pct:.1f}% / {b_tr.profit_factor:.2f} | "
            f"{b_ho.total_return_pct:+.2f}% / {b_ho.max_drawdown_pct:.1f}% / {b_ho.profit_factor:.2f} / ${b_ho.pnl_excl_top3_usdt:+.2f} | "
            f"**{best.verdict}** |"
        )

        detailed_sections.extend([
            "",
            f"### `{strat_name}` (Grid: {len(candidates)} variants, {prof_count} profitable on Train, {elig_count} passed all guardrails)",
            "",
            "| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |",
            "| --- | --- | --- | --- | --- | --- |",
            f"| *Current Config* | N/A | N/A | {base_train.total_return_pct:+.2f}% ({base_train.max_drawdown_pct:.1f}%, PF {base_train.profit_factor:.2f}, {base_train.trade_count}t) | "
            f"{base_hold.total_return_pct:+.2f}% ({base_hold.max_drawdown_pct:.1f}%, PF {base_hold.profit_factor:.2f}, {base_hold.trade_count}t, ${base_hold.pnl_excl_top3_usdt:+.2f}) | BASELINE |",
        ])
        for item in validated_top:
            ev = item.evaluated
            tr = ev.train
            ho = item.holdout
            status_note = item.verdict if ev.eligible else f"{item.verdict} ({', '.join(ev.ineligible_reasons)})"
            detailed_sections.append(
                f"| `{ev.candidate.label}` | {ev.plateau_score:.2f} | {ev.neighbor_profitable_ratio * 100:.0f}% ({ev.neighbor_count}) | "
                f"{tr.total_return_pct:+.2f}% ({tr.max_drawdown_pct:.1f}%, PF {tr.profit_factor:.2f}, {tr.trade_count}t) | "
                f"{ho.total_return_pct:+.2f}% ({ho.max_drawdown_pct:.1f}%, PF {ho.profit_factor:.2f}, {ho.trade_count}t, ${ho.pnl_excl_top3_usdt:+.2f}) | "
                f"{status_note} |"
            )

        if best.verdict.startswith("PASS") or best.verdict.startswith("CAUTION"):
            toml_recommendations.extend([
                f"### `{strat_name}` ({best.verdict})",
                "",
                "```toml",
                b_ev.candidate.toml_snippet,
                "```",
                "",
            ])

    lines.extend([
        "",
        "## 2. Per-Strategy Top Plateau Candidates vs. Current Config",
        *detailed_sections,
        "",
        "## 3. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)",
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


if __name__ == "__main__":
    run_anti_overfitting_optimizer()
