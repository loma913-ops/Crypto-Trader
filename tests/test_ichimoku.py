"""Unit tests for strictly causal Ichimoku strategy and strategy comparison scorecard."""

from decimal import Decimal

from backtest.compare_strategies import StrategyEvaluation, score_evaluations
from backtest.run_backtest import BacktestSummary
from adapters.base import Candle
from config import IchimokuConfig, StrategyCommonConfig, load_config
from core.strategies.base import ExitSignal, RatchetSignal
from core.strategies.ichimoku import IchimokuStrategy, compute_ichimoku_components


def _uptrend_candles(count: int) -> list[Candle]:
    candles: list[Candle] = []
    for idx in range(count):
        base = Decimal("100") + Decimal(idx * 2)
        candles.append(
            Candle(
                open_time_ms=idx * 14_400_000,
                close_time_ms=(idx + 1) * 14_400_000 - 1,
                open=base,
                high=base + Decimal("3"),
                low=base - Decimal("1"),
                close=base + Decimal("2"),
                volume=Decimal("10"),
                quote_volume=Decimal("1000"),
            )
        )
    return candles


def _common_cfg() -> StrategyCommonConfig:
    return StrategyCommonConfig(
        atr_period=2,
        atr_stop_multiplier=Decimal("2.0"),
        stop_ratchet_min_pct=Decimal("0.005"),
        stop_ratchet_min_ticks=2,
        reentry_cooldown_bars=2,
        leader_regime_enabled=False,
        leader_regime_symbol="BTC_USDT",
    )


def test_ichimoku_strictly_causal_no_lookahead() -> None:
    params = IchimokuConfig(
        tenkan_period=2,
        kijun_period=4,
        senkou_b_period=6,
        displacement=3,
        require_bullish_future_kumo=True,
        require_chikou_above_price=True,
        exit_mode="kijun_cross",
    )
    candles_a = _uptrend_candles(20)
    candles_b = list(candles_a)
    # Dramatically perturb future bars after index 12
    for idx in range(13, 20):
        candles_b[idx] = Candle(
            open_time_ms=idx * 14_400_000,
            close_time_ms=(idx + 1) * 14_400_000 - 1,
            open=Decimal("9999"),
            high=Decimal("10000"),
            low=Decimal("1"),
            close=Decimal("5"),
            volume=Decimal("10"),
            quote_volume=Decimal("1000"),
        )

    prep_a = compute_ichimoku_components(candles_a, params, atr_period=2)
    prep_b = compute_ichimoku_components(candles_b, params, atr_period=2)

    for idx in range(13):
        assert prep_a.tenkan[idx] == prep_b.tenkan[idx]
        assert prep_a.kijun[idx] == prep_b.kijun[idx]
        assert prep_a.current_span_a[idx] == prep_b.current_span_a[idx]
        assert prep_a.current_span_b[idx] == prep_b.current_span_b[idx]
        assert prep_a.future_span_a[idx] == prep_b.future_span_a[idx]
        assert prep_a.future_span_b[idx] == prep_b.future_span_b[idx]


def test_ichimoku_entry_ratchet_and_exit_modes() -> None:
    params = IchimokuConfig(
        tenkan_period=2,
        kijun_period=4,
        senkou_b_period=6,
        displacement=3,
        require_bullish_future_kumo=True,
        require_chikou_above_price=True,
        exit_mode="kijun_cross",
    )
    strat = IchimokuStrategy(params, _common_cfg())
    candles = _uptrend_candles(15)
    prepared = strat.prepare(candles)

    cand = strat.evaluate_entry(
        symbol="BTC_USDT",
        candles=candles,
        bar_index=12,
        prepared=prepared,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.strategy_name == "ichimoku"
    assert cand.breakout_score > Decimal("0")
    assert "kumo_top" in cand.metadata

    ratchet = strat.evaluate_open(
        symbol="BTC_USDT",
        candles=candles,
        bar_index=13,
        prepared=prepared,
        current_stop_price=Decimal("100"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(ratchet, RatchetSignal)

    # Append a sharp drop below Kijun to trigger kijun_cross exit
    drop_candles = list(candles) + [
        Candle(
            open_time_ms=15 * 14_400_000,
            close_time_ms=16 * 14_400_000 - 1,
            open=Decimal("125"),
            high=Decimal("126"),
            low=Decimal("90"),
            close=Decimal("95"),
            volume=Decimal("10"),
            quote_volume=Decimal("1000"),
        )
    ]
    drop_prep = strat.prepare(drop_candles)
    exit_sig = strat.evaluate_open(
        symbol="BTC_USDT",
        candles=drop_candles,
        bar_index=15,
        prepared=drop_prep,
        current_stop_price=Decimal("80"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reason == "ICHIMOKU_KIJUN_CROSS"


def test_score_evaluations_ranks_higher_performer_first() -> None:
    cfg = load_config()
    strong = StrategyEvaluation(
        label="strong",
        summary=BacktestSummary(
            strategy_name="strong",
            initial_capital_usdt=Decimal("400"),
            final_equity_usdt=Decimal("480"),
            total_return_pct=Decimal("20"),
            cagr_pct=Decimal("9"),
            max_drawdown_pct=Decimal("15"),
            calmar_ratio=Decimal("0.60"),
            trade_count=100,
            win_rate_pct=Decimal("40"),
            profit_factor=Decimal("1.40"),
            expectancy_usdt=Decimal("0.80"),
            closed_pnl_usdt=Decimal("80"),
            top3_trades_pnl_usdt=Decimal("30"),
            pnl_excl_top3_usdt=Decimal("50"),
            daily_halt_breaches=0,
            drawdown_halt_breaches=0,
            open_positions_at_end=0,
            candle_gaps_detected=0,
            skipped_min_notional={"BTC_USDT": 0},
            skipped_insufficient_reserve=0,
            trades_by_symbol={"BTC_USDT": 100},
            bars_evaluated=4000,
        ),
        oos_folds=(),
        oos_avg_return_pct=Decimal("3.5"),
        oos_positive_folds=4,
        oos_positive_ratio=Decimal("0.67"),
        oos_worst_dd_pct=Decimal("10"),
    )
    weak = StrategyEvaluation(
        label="weak",
        summary=BacktestSummary(
            strategy_name="weak",
            initial_capital_usdt=Decimal("400"),
            final_equity_usdt=Decimal("380"),
            total_return_pct=Decimal("-5"),
            cagr_pct=Decimal("-2"),
            max_drawdown_pct=Decimal("25"),
            calmar_ratio=Decimal("-0.08"),
            trade_count=100,
            win_rate_pct=Decimal("28"),
            profit_factor=Decimal("0.85"),
            expectancy_usdt=Decimal("-0.20"),
            closed_pnl_usdt=Decimal("-20"),
            top3_trades_pnl_usdt=Decimal("10"),
            pnl_excl_top3_usdt=Decimal("-30"),
            daily_halt_breaches=1,
            drawdown_halt_breaches=1,
            open_positions_at_end=0,
            candle_gaps_detected=0,
            skipped_min_notional={"BTC_USDT": 0},
            skipped_insufficient_reserve=0,
            trades_by_symbol={"BTC_USDT": 100},
            bars_evaluated=4000,
        ),
        oos_folds=(),
        oos_avg_return_pct=Decimal("-1.5"),
        oos_positive_folds=1,
        oos_positive_ratio=Decimal("0.17"),
        oos_worst_dd_pct=Decimal("18"),
    )

    ranked = score_evaluations([weak, strong], cfg.comparison)
    assert ranked[0].evaluation.label == "strong"
    assert ranked[0].composite_score == Decimal("100")
    assert ranked[1].composite_score == Decimal("0")
