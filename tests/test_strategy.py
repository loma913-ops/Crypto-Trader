"""Unit tests for pure-Python Decimal indicators, Donchian+EMA strategy, and ranking."""

from decimal import Decimal
import pytest

from adapters.base import Candle, MarketRules
from config import DonchianEmaConfig, StrategyCommonConfig, load_config
import core.strategy as strategy_facade
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    rank_entry_candidates,
)
from core.strategies.donchian_ema import DonchianEmaStrategy
from core.strategies.indicators import compute_ema_series, compute_wilder_atr_series
from core.strategies.registry import build_strategy, list_registered_strategies


def _make_candle(idx: int, o: str, h: str, l: str, c: str) -> Candle:
    return Candle(
        open_time_ms=idx * 14_400_000,
        close_time_ms=(idx + 1) * 14_400_000 - 1,
        open=Decimal(o),
        high=Decimal(h),
        low=Decimal(l),
        close=Decimal(c),
        volume=Decimal("10"),
        quote_volume=Decimal("1000"),
    )


def _donchian_strategy() -> DonchianEmaStrategy:
    return DonchianEmaStrategy(
        params=DonchianEmaConfig(
            ema_period=3,
            donchian_entry_lookback=3,
            donchian_exit_lookback=2,
        ),
        common=StrategyCommonConfig(
            atr_period=2,
            atr_stop_multiplier=Decimal("2.0"),
            stop_ratchet_min_pct=Decimal("0.01"),
            stop_ratchet_min_ticks=2,
            reentry_cooldown_bars=2,
            leader_regime_enabled=False,
            leader_regime_symbol="BTC_USDC",
        ),
    )


def test_registry_builds_configured_strategies() -> None:
    cfg = load_config()
    assert list_registered_strategies() == (
        "donchian_ema",
        "ichimoku",
        "keltner_breakout",
        "supertrend_rsi",
        "dual_ema_adx",
        "custom",
        "parabolic_sar",
    )
    for name in list_registered_strategies():
        assert build_strategy(cfg.strategy, name).name == name
    with pytest.raises(ValueError, match="Unknown trading strategy"):
        build_strategy(cfg.strategy, "invalid_name")


def test_compute_ema_series_exact_decimal() -> None:
    closes = [Decimal("10"), Decimal("20"), Decimal("30"), Decimal("40")]
    emas = compute_ema_series(closes, period=3)
    assert emas[:2] == [None, None]
    assert emas[2] == Decimal("20")
    assert emas[3] == Decimal("30")


def test_compute_wilder_atr_series() -> None:
    candles = [
        _make_candle(0, "100", "105", "95", "100"),
        _make_candle(1, "100", "110", "98", "108"),
        _make_candle(2, "108", "112", "102", "106"),
        _make_candle(3, "106", "116", "104", "114"),
    ]
    atrs = compute_wilder_atr_series(candles, period=2)
    assert atrs[:2] == [None, None]
    assert atrs[2] == Decimal("11")
    assert atrs[3] == Decimal("11.5")


def test_donchian_entry_respects_cooldown_and_breakout() -> None:
    strat = _donchian_strategy()
    candles = [
        _make_candle(0, "100", "102", "98", "101"),
        _make_candle(1, "101", "104", "99", "102"),
        _make_candle(2, "102", "105", "100", "103"),
        _make_candle(3, "103", "110", "102", "109"),
    ]
    prepared = strat.prepare(candles)

    blocked = strat.evaluate_entry(
        symbol="BTC_USDC",
        candles=candles,
        bar_index=3,
        prepared=prepared,
        has_open_position=False,
        cooldown_remaining_bars=1,
    )
    assert blocked is None

    cand = strat.evaluate_entry(
        symbol="BTC_USDC",
        candles=candles,
        bar_index=3,
        prepared=prepared,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.strategy_name == "donchian_ema"
    assert cand.metadata["prior_donchian_high"] == "105"
    assert cand.initial_stop_price < cand.close


def test_donchian_open_position_ratchet_and_exit() -> None:
    strat = _donchian_strategy()
    candles = [
        _make_candle(0, "100", "105", "98", "104"),
        _make_candle(1, "104", "108", "101", "107"),
        _make_candle(2, "107", "120", "106", "118"),
        _make_candle(3, "118", "118", "95", "96"),
    ]
    prepared = strat.prepare(candles)

    ratchet = strat.evaluate_open(
        symbol="ETH_USDC",
        candles=candles,
        bar_index=2,
        prepared=prepared,
        current_stop_price=Decimal("90"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(ratchet, RatchetSignal)
    assert ratchet.new_stop_price > Decimal("90")

    exit_sig = strat.evaluate_open(
        symbol="ETH_USDC",
        candles=candles,
        bar_index=3,
        prepared=prepared,
        current_stop_price=Decimal("100"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reference_price == Decimal("101")


def test_rank_entry_candidates_score_and_tiebreak() -> None:
    c1 = EntryCandidate(
        symbol="LINK_USDC",
        strategy_name="donchian_ema",
        close=Decimal("20"),
        atr_value=Decimal("1"),
        breakout_score=Decimal("2"),
        initial_stop_price=Decimal("17"),
    )
    c2 = EntryCandidate(
        symbol="BTC_USDC",
        strategy_name="donchian_ema",
        close=Decimal("100"),
        atr_value=Decimal("1"),
        breakout_score=Decimal("2"),
        initial_stop_price=Decimal("97"),
    )
    c3 = EntryCandidate(
        symbol="SOL_USDC",
        strategy_name="donchian_ema",
        close=Decimal("50"),
        atr_value=Decimal("1"),
        breakout_score=Decimal("5"),
        initial_stop_price=Decimal("47"),
    )
    ranked = rank_entry_candidates(
        [c1, c2, c3],
        ["BTC_USDC", "ETH_USDC", "SOL_USDC", "LINK_USDC"],
    )
    assert [c.symbol for c in ranked] == ["SOL_USDC", "BTC_USDC", "LINK_USDC"]


def test_strategy_facade_exports_and_market_rules_lot_size() -> None:
    for symbol_name in strategy_facade.__all__:
        assert hasattr(strategy_facade, symbol_name)
    rules = MarketRules("BTC_USDC", "BTC", "USDC", 2, 6, Decimal("1"), Decimal("0.00001"), "NORMAL")
    assert rules.tick_size == Decimal("0.01")
    assert rules.lot_size == Decimal("0.000001")
