"""Shared L1-plateau grid builder and strategy-agnostic rolling/anchored walk-forward engine."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle, MarketRules
from backtest.run_backtest import (
    BacktestSummary,
    PreparedStrategyCache,
    SimulationContext,
    build_simulation_context,
    prepare_strategy_cache,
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
    ParabolicSarConfig,
    SupertrendRsiConfig,
)
from core.strategies.base import TradingStrategy
from core.strategies.custom import CustomStrategy
from core.strategies.donchian_ema import DonchianEmaStrategy
from core.strategies.dual_ema_adx import DualEmaAdxStrategy
from core.strategies.ichimoku import IchimokuStrategy
from core.strategies.keltner_breakout import KeltnerBreakoutStrategy
from core.strategies.parabolic_sar import ParabolicSarStrategy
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
    """Grid candidate evaluated on a Train window with L1 neighbor plateau stability."""

    candidate: GridCandidate
    train: BacktestSummary
    point_score: Decimal
    plateau_score: Decimal
    neighbor_count: int
    neighbor_profitable_ratio: Decimal
    eligible: bool
    ineligible_reasons: tuple[str, ...]


@dataclass(frozen=True)
class WalkForwardFoldResult:
    """One blind out-of-sample fold selected strictly on prior Train plateau stability."""

    fold_index: int
    train_start_dt: str
    train_end_dt: str
    test_start_dt: str
    test_end_dt: str
    selected_label: str
    used_fallback: bool
    train_return_pct: Decimal
    oos_summary: BacktestSummary


@dataclass(frozen=True)
class WalkForwardSummary:
    """Aggregated multi-fold blind walk-forward result for one strategy."""

    strategy_name: str
    mode: str
    folds: tuple[WalkForwardFoldResult, ...]
    compounded_oos_return_pct: Decimal
    positive_folds: int
    positive_fold_ratio: Decimal
    fallback_count: int
    avg_oos_sharpe: Decimal
    worst_oos_dd_pct: Decimal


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

    return sorted(
        evaluated,
        key=lambda e: (e.eligible, e.plateau_score, e.point_score),
        reverse=True,
    )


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

    if strategy_name == "parabolic_sar":
        g = opt.parabolic_sar
        base = cfg.strategy.parabolic_sar
        for i_t, t_ema in enumerate(g.trend_ema_periods):
            for i_s, af_start in enumerate(g.af_starts):
                for i_st, af_step in enumerate(g.af_steps):
                    for i_m, af_max in enumerate(g.af_maxs):
                        if af_start > af_max:
                            continue
                        params = ParabolicSarConfig(
                            trend_ema_period=t_ema,
                            af_start=af_start,
                            af_step=af_step,
                            af_max=af_max,
                            require_fresh_flip=base.require_fresh_flip,
                            use_sar_as_trailing_stop=base.use_sar_as_trailing_stop,
                        )
                        toml = (
                            "[strategy.parabolic_sar]\n"
                            f"trend_ema_period = {t_ema}\n"
                            f'af_start = "{af_start}"\n'
                            f'af_step = "{af_step}"\n'
                            f'af_max = "{af_max}"\n'
                            f"require_fresh_flip = {'true' if base.require_fresh_flip else 'false'}\n"
                            f"use_sar_as_trailing_stop = {'true' if base.use_sar_as_trailing_stop else 'false'}"
                        )
                        out.append(
                            GridCandidate(
                                strategy_name=strategy_name,
                                label=f"t_ema={t_ema}, af={af_start}/{af_step}/{af_max}",
                                coords=(i_t, i_s, i_st, i_m),
                                strategy=ParabolicSarStrategy(params, common),
                                toml_snippet=toml,
                            )
                        )
        return out

    raise ValueError(f"Unsupported optimizer strategy: {strategy_name!r}")


def _fmt_date(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def run_rolling_walk_forward(
    *,
    cfg: AgentConfig,
    strategy_name: str,
    candles_by_symbol: dict[str, list[Candle]],
    market_rules: dict[str, MarketRules],
    common_ts: Sequence[int],
    aligned_start: int,
    regime_candles_by_symbol: dict[str, list[Candle]] | None = None,
    candidates: Sequence[GridCandidate] | None = None,
    sim_context: SimulationContext | None = None,
    prepared_by_label: dict[str, PreparedStrategyCache] | None = None,
    baseline_prepared: PreparedStrategyCache | None = None,
) -> WalkForwardSummary:
    """Execute strategy-agnostic rolling or anchored walk-forward validation using L1 plateau selection."""
    grid = list(candidates) if candidates is not None else build_grid_candidates(strategy_name, cfg)
    if not grid:
        raise ValueError(f"Walk-forward grid for {strategy_name!r} produced zero valid candidates.")

    baseline_strategy = build_strategy(cfg.strategy, strategy_name)
    sim_ctx = sim_context or build_simulation_context(
        config=cfg,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
    )
    prep_map: dict[str, PreparedStrategyCache] = (
        dict(prepared_by_label) if prepared_by_label is not None else {}
    )
    for cand in grid:
        if cand.label not in prep_map:
            prep_map[cand.label] = prepare_strategy_cache(
                config=cfg,
                strategy=cand.strategy,
                candles_by_symbol=candles_by_symbol,
                regime_candles_by_symbol=regime_candles_by_symbol,
                sim_context=sim_ctx,
            )
    base_prep = baseline_prepared or prepare_strategy_cache(
        config=cfg,
        strategy=baseline_strategy,
        candles_by_symbol=candles_by_symbol,
        regime_candles_by_symbol=regime_candles_by_symbol,
        sim_context=sim_ctx,
    )

    wf_opt_cfg = replace(cfg.optimizer, min_train_trades=cfg.optimizer.walk_forward_min_train_trades)
    mode = cfg.optimizer.walk_forward_mode

    train_bars = cfg.backtest.walk_forward_train_bars
    test_bars = cfg.backtest.walk_forward_test_bars
    step_bars = cfg.backtest.walk_forward_step_bars
    total_bars = len(common_ts)

    folds: list[WalkForwardFoldResult] = []
    compounded = Decimal("1")
    cursor = aligned_start + train_bars
    fold_idx = 1

    while cursor + test_bars <= total_bars:
        fold_end = cursor + test_bars
        train_start = aligned_start if mode == "anchored" else (cursor - train_bars)

        raw_train: list[tuple[GridCandidate, BacktestSummary]] = []
        for cand in grid:
            tr_res = run_simulation(
                config=cfg,
                strategy=cand.strategy,
                candles_by_symbol=candles_by_symbol,
                market_rules=market_rules,
                initial_capital_usdc=cfg.backtest.initial_capital_usdc,
                start_bar_offset=train_start,
                end_bar_offset=cursor,
                regime_candles_by_symbol=regime_candles_by_symbol,
                sim_context=sim_ctx,
                prepared_cache=prep_map[cand.label],
            )
            raw_train.append((cand, tr_res))

        ranked = score_plateau_candidates(raw_train, wf_opt_cfg)
        top_ranked = ranked[0]
        if top_ranked.eligible:
            chosen_strategy = top_ranked.candidate.strategy
            chosen_prep = prep_map[top_ranked.candidate.label]
            chosen_label = top_ranked.candidate.label
            train_ret = top_ranked.train.total_return_pct
            used_fallback = False
        else:
            chosen_strategy = baseline_strategy
            chosen_prep = base_prep
            chosen_label = "baseline (fallback)"
            base_tr = run_simulation(
                config=cfg,
                strategy=baseline_strategy,
                candles_by_symbol=candles_by_symbol,
                market_rules=market_rules,
                initial_capital_usdc=cfg.backtest.initial_capital_usdc,
                start_bar_offset=train_start,
                end_bar_offset=cursor,
                regime_candles_by_symbol=regime_candles_by_symbol,
                sim_context=sim_ctx,
                prepared_cache=base_prep,
            )
            train_ret = base_tr.total_return_pct
            used_fallback = True

        oos_res = run_simulation(
            config=cfg,
            strategy=chosen_strategy,
            candles_by_symbol=candles_by_symbol,
            market_rules=market_rules,
            initial_capital_usdc=cfg.backtest.initial_capital_usdc,
            start_bar_offset=cursor,
            end_bar_offset=fold_end,
            regime_candles_by_symbol=regime_candles_by_symbol,
            sim_context=sim_ctx,
            prepared_cache=chosen_prep,
        )
        compounded *= Decimal("1") + (oos_res.total_return_pct / Decimal("100"))
        folds.append(
            WalkForwardFoldResult(
                fold_index=fold_idx,
                train_start_dt=_fmt_date(common_ts[train_start]),
                train_end_dt=_fmt_date(common_ts[cursor - 1]),
                test_start_dt=_fmt_date(common_ts[cursor]),
                test_end_dt=_fmt_date(common_ts[fold_end - 1]),
                selected_label=chosen_label,
                used_fallback=used_fallback,
                train_return_pct=train_ret,
                oos_summary=oos_res,
            )
        )
        cursor += step_bars
        fold_idx += 1

    fold_count = len(folds)
    compounded_ret = (compounded - Decimal("1")) * Decimal("100")
    pos_folds = sum(1 for f in folds if f.oos_summary.total_return_pct > Decimal("0"))
    pos_ratio = (Decimal(pos_folds) / Decimal(fold_count)) if fold_count else Decimal("0")
    fallback_count = sum(1 for f in folds if f.used_fallback)
    avg_sharpe = (
        sum((f.oos_summary.sharpe_ratio for f in folds), Decimal("0")) / Decimal(fold_count)
        if fold_count
        else Decimal("0")
    )
    worst_dd = max((f.oos_summary.max_drawdown_pct for f in folds), default=Decimal("0"))

    return WalkForwardSummary(
        strategy_name=strategy_name,
        mode=mode,
        folds=tuple(folds),
        compounded_oos_return_pct=compounded_ret,
        positive_folds=pos_folds,
        positive_fold_ratio=pos_ratio,
        fallback_count=fallback_count,
        avg_oos_sharpe=avg_sharpe,
        worst_oos_dd_pct=worst_dd,
    )
