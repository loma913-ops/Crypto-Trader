"""Unit tests for Keltner Breakout, Supertrend+RSI, Dual EMA+ADX, and their Decimal indicators."""

from decimal import Decimal

from adapters.base import Candle
from config import (
    CustomStrategyConfig,
    DualEmaAdxConfig,
    KeltnerBreakoutConfig,
    ParabolicSarConfig,
    StrategyCommonConfig,
    SupertrendRsiConfig,
)
from core.strategies.base import ExitSignal, RatchetSignal
from core.strategies.custom import CustomStrategy
from core.strategies.dual_ema_adx import DualEmaAdxStrategy
from core.strategies.indicators import (
    compute_adx_series,
    compute_parabolic_sar_series,
    compute_rsi_series,
    compute_supertrend_series,
)
from core.strategies.keltner_breakout import KeltnerBreakoutStrategy
from core.strategies.parabolic_sar import ParabolicSarStrategy
from core.strategies.supertrend_rsi import SupertrendRsiStrategy


def _bar(idx: int, o: str, h: str, l: str, c: str) -> Candle:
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


def test_rsi_supertrend_and_adx_are_strictly_causal() -> None:
    candles_a = [
        _bar(i, str(100 + i * 2), str(103 + i * 2), str(99 + i * 2), str(102 + i * 2))
        for i in range(15)
    ]
    candles_b = list(candles_a)
    for i in range(10, 15):
        candles_b[i] = _bar(i, "500", "510", "50", "60")

    rsi_a = compute_rsi_series([c.close for c in candles_a], period=3)
    rsi_b = compute_rsi_series([c.close for c in candles_b], period=3)
    st_a, dir_a = compute_supertrend_series(candles_a, atr_period=3, multiplier=Decimal("2.0"))
    st_b, dir_b = compute_supertrend_series(candles_b, atr_period=3, multiplier=Decimal("2.0"))
    adx_a, pdi_a, mdi_a = compute_adx_series(candles_a, period=3)
    adx_b, pdi_b, mdi_b = compute_adx_series(candles_b, period=3)

    for i in range(10):
        assert rsi_a[i] == rsi_b[i]
        assert st_a[i] == st_b[i]
        assert dir_a[i] == dir_b[i]
        assert adx_a[i] == adx_b[i]
        assert pdi_a[i] == pdi_b[i]
        assert mdi_a[i] == mdi_b[i]

    assert rsi_a[9] == Decimal("100")
    assert adx_a[9] is not None and adx_a[9] > Decimal("50")
    assert pdi_a[9] is not None and mdi_a[9] is not None and pdi_a[9] > mdi_a[9]


def test_keltner_breakout_entry_and_exit() -> None:
    strat = KeltnerBreakoutStrategy(
        params=KeltnerBreakoutConfig(
            trend_ema_period=5,
            channel_ema_period=5,
            channel_atr_period=4,
            upper_atr_multiplier=Decimal("1.5"),
            exit_atr_multiplier=Decimal("0.0"),
        ),
        common=_common_cfg(),
    )
    candles = [
        _bar(0, "100", "101", "99", "100"),
        _bar(1, "100", "101", "99", "100"),
        _bar(2, "100", "101", "99", "100"),
        _bar(3, "100", "101", "99", "100"),
        _bar(4, "100", "101", "99", "100"),
        _bar(5, "100", "112", "100", "112"),
        _bar(6, "112", "112", "92", "93"),
    ]
    prep = strat.prepare(candles)

    cand = strat.evaluate_entry(
        symbol="BTC_USDT",
        candles=candles,
        bar_index=5,
        prepared=prep,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.strategy_name == "keltner_breakout"
    assert cand.breakout_score > Decimal("0")

    exit_sig = strat.evaluate_open(
        symbol="BTC_USDT",
        candles=candles,
        bar_index=6,
        prepared=prep,
        current_stop_price=Decimal("80"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reason == "KELTNER_TREND_EXIT"


def test_supertrend_rsi_fresh_flip_and_bearish_exit() -> None:
    strat = SupertrendRsiStrategy(
        params=SupertrendRsiConfig(
            trend_ema_period=3,
            st_atr_period=2,
            st_multiplier=Decimal("1.5"),
            rsi_period=2,
            rsi_min=Decimal("40"),
            rsi_max=Decimal("95"),
            require_fresh_flip=True,
        ),
        common=_common_cfg(),
    )
    candles = [
        _bar(0, "110", "111", "105", "106"),
        _bar(1, "106", "107", "101", "102"),
        _bar(2, "102", "103", "97", "98"),
        _bar(3, "98", "99", "95", "96"),
        # Sharp reversal flips Supertrend bullish and clears EMA(3)
        _bar(4, "96", "112", "96", "111"),
        # Second bullish bar blocked by require_fresh_flip=True
        _bar(5, "111", "115", "110", "114"),
        # Sharp crash flips Supertrend bearish
        _bar(6, "114", "114", "85", "86"),
    ]
    prep = strat.prepare(candles)

    cand = strat.evaluate_entry(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=4,
        prepared=prep,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.strategy_name == "supertrend_rsi"

    blocked = strat.evaluate_entry(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=5,
        prepared=prep,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert blocked is None

    exit_sig = strat.evaluate_open(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=6,
        prepared=prep,
        current_stop_price=Decimal("70"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reason == "SUPERTREND_BEARISH_FLIP"


def test_dual_ema_adx_entry_and_bearish_cross_exit() -> None:
    strat = DualEmaAdxStrategy(
        params=DualEmaAdxConfig(
            trend_ema_period=4,
            fast_ema_period=2,
            slow_ema_period=4,
            adx_period=2,
            adx_threshold=Decimal("20"),
            require_fresh_signal=True,
        ),
        common=_common_cfg(),
    )
    candles = [
        _bar(0, "105", "106", "103", "104"),
        _bar(1, "104", "105", "101", "102"),
        _bar(2, "102", "103", "99", "100"),
        _bar(3, "100", "101", "97", "98"),
        _bar(4, "98", "99", "96", "97"),
        _bar(5, "97", "106", "97", "105"),
        _bar(6, "105", "114", "104", "113"),
        _bar(7, "113", "114", "90", "91"),
    ]
    prep = strat.prepare(candles)

    entries = [
        strat.evaluate_entry(
            symbol="ETH_USDT",
            candles=candles,
            bar_index=i,
            prepared=prep,
            has_open_position=False,
            cooldown_remaining_bars=0,
        )
        for i in range(4, 7)
    ]
    valid = [e for e in entries if e is not None]
    assert len(valid) == 1
    assert valid[0].strategy_name == "dual_ema_adx"

    exit_sig = strat.evaluate_open(
        symbol="ETH_USDT",
        candles=candles,
        bar_index=7,
        prepared=prep,
        current_stop_price=Decimal("70"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reason == "DUAL_EMA_BEARISH_CROSS"


def test_custom_strategy_regime_entry_wide_ratchet_and_exit() -> None:
    strat = CustomStrategy(
        params=CustomStrategyConfig(
            trend_ema_period=3,
            st_atr_period=2,
            st_multiplier=Decimal("1.5"),
            rsi_period=2,
            rsi_min=Decimal("40"),
            rsi_max=Decimal("95"),
            adx_period=2,
            adx_min=Decimal("18"),
            require_di_bullish=True,
            require_fresh_flip=True,
            trail_atr_multiplier=Decimal("4.5"),
            trail_step1_r=Decimal("2.5"),
            trail_step1_atr_multiplier=Decimal("3.0"),
            trail_step2_r=Decimal("4.0"),
            trail_step2_atr_multiplier=Decimal("2.0"),
        ),
        common=_common_cfg(),
    )
    candles = [
        _bar(0, "110", "111", "105", "106"),
        _bar(1, "106", "107", "101", "102"),
        _bar(2, "102", "103", "97", "98"),
        _bar(3, "98", "99", "95", "96"),
        # Sharp reversal flips Supertrend bullish and clears EMA(3)
        _bar(4, "96", "112", "96", "111"),
        # Strong continuation builds ADX/+DI and triggers wide ATR ratchet
        _bar(5, "111", "130", "110", "128"),
        # Sharp crash flips Supertrend bearish
        _bar(6, "128", "128", "80", "82"),
    ]
    prep = strat.prepare(candles)

    cand = strat.evaluate_entry(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=4,
        prepared=prep,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.strategy_name == "custom"

    # Second bullish bar blocked by require_fresh_flip=True
    assert (
        strat.evaluate_entry(
            symbol="SOL_USDT",
            candles=candles,
            bar_index=5,
            prepared=prep,
            has_open_position=False,
            cooldown_remaining_bars=0,
        )
        is None
    )

    # Strong bullish continuation passes ADX/DI regime gate
    assert strat.is_regime_bullish(candles=candles, bar_index=5, prepared=prep) is True
    assert strat.is_regime_bullish(candles=candles, bar_index=6, prepared=prep) is False

    # Wide trailing ratchet (4.5 * ATR) ratchets up from low stop
    ratchet = strat.evaluate_open(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=5,
        prepared=prep,
        current_stop_price=Decimal("40"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(ratchet, RatchetSignal)
    atr_5 = prep.stop_atrs[5]
    assert atr_5 is not None
    assert ratchet.new_stop_price == Decimal("128") - (Decimal("4.5") * atr_5)

    # Stepped profit-lock tightens trail multiplier at >= 2.5R (3.0 ATR) and >= 4.0R (2.0 ATR)
    ratchet_step1 = strat.evaluate_open(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=5,
        prepared=prep,
        current_stop_price=Decimal("40"),
        tick_size=Decimal("0.01"),
        entry_price=Decimal("100"),
        initial_stop_price=Decimal("90"),
        peak_price=Decimal("125"),  # 2.5R
    )
    assert isinstance(ratchet_step1, RatchetSignal)
    assert ratchet_step1.new_stop_price == Decimal("128") - (Decimal("3.0") * atr_5)

    ratchet_step2 = strat.evaluate_open(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=5,
        prepared=prep,
        current_stop_price=Decimal("40"),
        tick_size=Decimal("0.01"),
        entry_price=Decimal("100"),
        initial_stop_price=Decimal("90"),
        peak_price=Decimal("140"),  # 4.0R
    )
    assert isinstance(ratchet_step2, RatchetSignal)
    assert ratchet_step2.new_stop_price == Decimal("128") - (Decimal("2.0") * atr_5)

    # Bearish Supertrend flip triggers trend exit
    exit_sig = strat.evaluate_open(
        symbol="SOL_USDT",
        candles=candles,
        bar_index=6,
        prepared=prep,
        current_stop_price=Decimal("40"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reason == "CUSTOM_SUPERTREND_BEARISH_FLIP"


def test_supertrend_atr_reuse_parity_and_bounds_safety() -> None:
    candles = [
        _bar(i, str(100 + i), str(103 + i), str(99 + i), str(102 + i))
        for i in range(12)
    ]
    common_same = _common_cfg()  # atr_period = 2
    strat_same = SupertrendRsiStrategy(
        params=SupertrendRsiConfig(
            trend_ema_period=3,
            st_atr_period=2,
            st_multiplier=Decimal("1.5"),
            rsi_period=2,
            rsi_min=Decimal("40"),
            rsi_max=Decimal("95"),
            require_fresh_flip=False,
        ),
        common=common_same,
    )
    prep_same = strat_same.prepare(candles)
    st_lines_direct, st_dirs_direct = compute_supertrend_series(candles, 2, Decimal("1.5"))
    assert prep_same.st_lines == st_lines_direct
    assert prep_same.st_directions == st_dirs_direct

    # Different ATR periods must compute distinct series cleanly.
    strat_diff = SupertrendRsiStrategy(
        params=SupertrendRsiConfig(
            trend_ema_period=3,
            st_atr_period=4,
            st_multiplier=Decimal("1.5"),
            rsi_period=2,
            rsi_min=Decimal("40"),
            rsi_max=Decimal("95"),
            require_fresh_flip=False,
        ),
        common=common_same,
    )
    prep_diff = strat_diff.prepare(candles)
    assert prep_diff.st_lines != prep_diff.stop_atrs

    # Out-of-bounds bar_index returns None safely instead of raising IndexError.
    assert (
        strat_same.evaluate_entry(
            symbol="BTC_USDT",
            candles=candles,
            bar_index=999,
            prepared=prep_same,
            has_open_position=False,
            cooldown_remaining_bars=0,
        )
        is None
    )
    assert (
        strat_same.evaluate_open(
            symbol="BTC_USDT",
            candles=candles,
            bar_index=-1,
            prepared=prep_same,
            current_stop_price=Decimal("90"),
            tick_size=Decimal("0.01"),
        )
        is None
    )


def test_parabolic_sar_causal_clamping_entry_ratchet_and_exit() -> None:
    candles_a = [
        _bar(i, str(100 + i * 2), str(103 + i * 2), str(99 + i * 2), str(102 + i * 2))
        for i in range(15)
    ]
    candles_b = list(candles_a)
    for i in range(10, 15):
        candles_b[i] = _bar(i, "200", "205", "50", "55")

    sar_a, dir_a = compute_parabolic_sar_series(
        candles_a, Decimal("0.02"), Decimal("0.02"), Decimal("0.20")
    )
    sar_b, dir_b = compute_parabolic_sar_series(
        candles_b, Decimal("0.02"), Decimal("0.02"), Decimal("0.20")
    )
    for i in range(10):
        assert sar_a[i] == sar_b[i]
        assert dir_a[i] == dir_b[i]

    # Bullish SAR must remain <= prior two lows while uptrend holds
    for i in range(2, 10):
        assert dir_a[i] == 1
        assert sar_a[i] is not None
        assert sar_a[i] <= min(candles_a[i - 1].low, candles_a[i - 2].low)

    # Reversal bar triggers bearish flip
    assert dir_b[10] == -1

    # Strategy entry, ratchet honoring stop_ratchet_min_pct, and bearish flip exit
    downtrend_then_flip = [
        _bar(0, "150", "152", "148", "149"),
        _bar(1, "149", "150", "140", "142"),
        _bar(2, "142", "143", "130", "132"),
        _bar(3, "132", "134", "120", "122"),
        _bar(4, "122", "125", "118", "120"),
        _bar(5, "120", "160", "119", "158"),  # sharp reversal above bearish SAR & EMA(3)
        _bar(6, "158", "166", "155", "165"),
        _bar(7, "165", "165", "110", "112"),  # crash below bullish SAR
    ]
    strat = ParabolicSarStrategy(
        params=ParabolicSarConfig(
            trend_ema_period=3,
            af_start=Decimal("0.02"),
            af_step=Decimal("0.02"),
            af_max=Decimal("0.20"),
            require_fresh_flip=True,
            use_sar_as_trailing_stop=True,
        ),
        common=_common_cfg(),
    )
    prep = strat.prepare(downtrend_then_flip)
    cand = strat.evaluate_entry(
        symbol="BTC_USDT",
        candles=downtrend_then_flip,
        bar_index=5,
        prepared=prep,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.strategy_name == "parabolic_sar"
    assert strat.is_regime_bullish(candles=downtrend_then_flip, bar_index=5, prepared=prep) is True

    # Small delta below min_pct_delta (0.005 * 140 = 0.70) must NOT emit RatchetSignal
    sar_6 = prep.sar_values[6]
    assert sar_6 is not None
    tiny_blocked = strat.evaluate_open(
        symbol="BTC_USDT",
        candles=downtrend_then_flip,
        bar_index=6,
        prepared=prep,
        current_stop_price=Decimal("140"),
        tick_size=Decimal("0.01"),
    )
    assert tiny_blocked is None

    ratchet = strat.evaluate_open(
        symbol="BTC_USDT",
        candles=downtrend_then_flip,
        bar_index=6,
        prepared=prep,
        current_stop_price=Decimal("100"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(ratchet, RatchetSignal)
    assert ratchet.new_stop_price > Decimal("100")

    exit_sig = strat.evaluate_open(
        symbol="BTC_USDT",
        candles=downtrend_then_flip,
        bar_index=7,
        prepared=prep,
        current_stop_price=Decimal("110"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(exit_sig, ExitSignal)
    assert exit_sig.reason == "PSAR_BEARISH_FLIP"
