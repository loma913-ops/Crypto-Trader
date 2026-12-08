"""Unit tests for anti-overfitting plateau scoring, spike rejection, and holdout verdicts."""

from decimal import Decimal

from backtest.optimize_strategies import (
    GridCandidate,
    build_grid_candidates,
    classify_holdout_verdict,
    score_plateau_candidates,
)
from backtest.run_backtest import BacktestSummary
from config import load_config


def _summary(
    ret: str,
    dd: str = "15",
    calmar: str = "0.5",
    pf: str = "1.2",
    trades: int = 40,
) -> BacktestSummary:
    return BacktestSummary(
        strategy_name="test",
        initial_capital_usdt=Decimal("400"),
        final_equity_usdt=Decimal("400") * (Decimal("1") + Decimal(ret) / Decimal("100")),
        total_return_pct=Decimal(ret),
        cagr_pct=Decimal(ret),
        max_drawdown_pct=Decimal(dd),
        calmar_ratio=Decimal(calmar),
        trade_count=trades,
        win_rate_pct=Decimal("40"),
        profit_factor=Decimal(pf),
        expectancy_usdt=Decimal("0.2"),
        closed_pnl_usdt=Decimal("10"),
        top3_trades_pnl_usdt=Decimal("5"),
        pnl_excl_top3_usdt=Decimal("5"),
        daily_halt_breaches=0,
        drawdown_halt_breaches=0,
        open_positions_at_end=0,
        candle_gaps_detected=0,
        skipped_min_notional={},
        skipped_insufficient_reserve=0,
        trades_by_symbol={},
        bars_evaluated=2000,
    )


def _cand(label: str, coords: tuple[int, ...]) -> GridCandidate:
    return GridCandidate(
        strategy_name="test",
        label=label,
        coords=coords,
        strategy=None,  # type: ignore[arg-type]
        toml_snippet="",
    )


def test_build_grid_candidates_for_all_strategies() -> None:
    cfg = load_config()
    for name in cfg.optimizer.strategies:
        cands = build_grid_candidates(name, cfg)
        assert len(cands) >= 12
        assert all(c.strategy_name == name for c in cands)
        assert all(f"[strategy.{name}]" in c.toml_snippet for c in cands)


def test_plateau_scoring_rejects_isolated_overfit_spike() -> None:
    cfg = load_config()
    # Isolated spike at (0, 0) with huge return (+50%), surrounded by deep losers at (0, 1) and (1, 0).
    # Stable plateau at (2, 2) with modest return (+8%), surrounded by profitable neighbors (2, 1) and (1, 2).
    raw = [
        (_cand("spike", (0, 0)), _summary("50", dd="12", calmar="3.0", pf="2.5", trades=40)),
        (_cand("spike_nbr_a", (0, 1)), _summary("-15", dd="25", calmar="-0.6", pf="0.7", trades=40)),
        (_cand("spike_nbr_b", (1, 0)), _summary("-12", dd="22", calmar="-0.5", pf="0.8", trades=40)),
        (_cand("plateau", (2, 2)), _summary("8", dd="14", calmar="0.5", pf="1.2", trades=40)),
        (_cand("plateau_nbr_a", (2, 1)), _summary("7", dd="15", calmar="0.45", pf="1.15", trades=40)),
        (_cand("plateau_nbr_b", (1, 2)), _summary("6", dd="15", calmar="0.40", pf="1.12", trades=40)),
    ]

    ranked = score_plateau_candidates(raw, cfg.optimizer)
    assert ranked[0].candidate.label.startswith("plateau")
    assert ranked[0].eligible is True

    spike = next(r for r in ranked if r.candidate.label == "spike")
    assert spike.eligible is False
    assert any("nbr_prof" in reason for reason in spike.ineligible_reasons)


def test_guardrails_and_holdout_verdicts() -> None:
    cfg = load_config()
    raw = [
        (_cand("low_trades", (0,)), _summary("15", dd="10", calmar="1.0", pf="1.5", trades=5)),
        (_cand("high_dd", (1,)), _summary("15", dd="45", calmar="0.3", pf="1.3", trades=50)),
        (_cand("valid", (2,)), _summary("10", dd="15", calmar="0.6", pf="1.2", trades=50)),
    ]
    ranked = score_plateau_candidates(raw, cfg.optimizer)
    by_label = {r.candidate.label: r for r in ranked}

    assert by_label["low_trades"].eligible is False
    assert by_label["high_dd"].eligible is False
    assert by_label["valid"].eligible is True

    assert classify_holdout_verdict(by_label["valid"], _summary("5", pf="1.2"), Decimal("-10"), cfg.optimizer) == "PASS"
    assert (
        classify_holdout_verdict(by_label["valid"], _summary("-2", dd="12", pf="0.9"), Decimal("-20"), cfg.optimizer)
        == "CAUTION (DEFENSIVE_ONLY)"
    )
    assert (
        classify_holdout_verdict(by_label["low_trades"], _summary("10", pf="1.5"), Decimal("-10"), cfg.optimizer)
        == "FAIL (NO_ROBUST_PLATEAU)"
    )
