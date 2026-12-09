"""Dual EMA crossover + ADX trend-strength + macro EMA strategy in pure Decimal."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle
from config import DualEmaAdxConfig, StrategyCommonConfig
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    evaluate_atr_ratchet,
)
from core.strategies.indicators import (
    compute_adx_series,
    compute_ema_series,
    compute_wilder_atr_series,
)


@dataclass(frozen=True)
class DualEmaAdxPrepared:
    """Precomputed trend/fast/slow EMAs, ADX/+DI/-DI, and stop ATR series."""

    trend_emas: list[Decimal | None]
    fast_emas: list[Decimal | None]
    slow_emas: list[Decimal | None]
    adx: list[Decimal | None]
    plus_di: list[Decimal | None]
    minus_di: list[Decimal | None]
    stop_atrs: list[Decimal | None]


class DualEmaAdxStrategy:
    """Long-only Dual EMA crossover filtered by Wilder ADX/+DI and macro EMA."""

    def __init__(self, params: DualEmaAdxConfig, common: StrategyCommonConfig) -> None:
        self._params = params
        self._common = common

    @property
    def name(self) -> str:
        return "dual_ema_adx"

    @property
    def warmup_bars(self) -> int:
        return max(
            self._params.trend_ema_period,
            self._params.slow_ema_period,
            (2 * self._params.adx_period) + 1,
            self._common.atr_period + 1,
        )

    @property
    def common_config(self) -> StrategyCommonConfig:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> DualEmaAdxPrepared:
        closes = [c.close for c in candles]
        adx, plus_di, minus_di = compute_adx_series(candles, self._params.adx_period)
        return DualEmaAdxPrepared(
            trend_emas=compute_ema_series(closes, self._params.trend_ema_period),
            fast_emas=compute_ema_series(closes, self._params.fast_ema_period),
            slow_emas=compute_ema_series(closes, self._params.slow_ema_period),
            adx=adx,
            plus_di=plus_di,
            minus_di=minus_di,
            stop_atrs=compute_wilder_atr_series(candles, self._common.atr_period),
        )

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: DualEmaAdxPrepared,
        has_open_position: bool,
        cooldown_remaining_bars: int,
    ) -> EntryCandidate | None:
        if (
            has_open_position
            or cooldown_remaining_bars > 0
            or bar_index < 1
            or bar_index >= len(candles)
        ):
            return None

        trend_ema = prepared.trend_emas[bar_index]
        fast_ema = prepared.fast_emas[bar_index]
        slow_ema = prepared.slow_emas[bar_index]
        adx_val = prepared.adx[bar_index]
        p_di = prepared.plus_di[bar_index]
        m_di = prepared.minus_di[bar_index]
        stop_atr = prepared.stop_atrs[bar_index]

        if (
            trend_ema is None
            or fast_ema is None
            or slow_ema is None
            or adx_val is None
            or p_di is None
            or m_di is None
            or stop_atr is None
            or stop_atr <= Decimal("0")
        ):
            return None

        close = candles[bar_index].close
        if close <= trend_ema or fast_ema <= slow_ema:
            return None
        if adx_val < self._params.adx_threshold or p_di <= m_di:
            return None

        if self._params.require_fresh_signal:
            prev_fast = prepared.fast_emas[bar_index - 1]
            prev_slow = prepared.slow_emas[bar_index - 1]
            prev_adx = prepared.adx[bar_index - 1]
            prev_already_aligned = (
                prev_fast is not None
                and prev_slow is not None
                and prev_adx is not None
                and prev_fast > prev_slow
                and prev_adx >= self._params.adx_threshold
            )
            if prev_already_aligned:
                return None

        initial_stop = close - (self._common.atr_stop_multiplier * stop_atr)
        if initial_stop <= Decimal("0") or initial_stop >= close:
            return None

        score = (fast_ema - slow_ema) / stop_atr
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=stop_atr,
            breakout_score=score,
            initial_stop_price=initial_stop,
            metadata={
                "fast_ema": str(fast_ema),
                "slow_ema": str(slow_ema),
                "adx": str(adx_val),
                "plus_di": str(p_di),
                "minus_di": str(m_di),
            },
        )

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: DualEmaAdxPrepared,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        if bar_index < 0 or bar_index >= len(candles):
            return None
        close = candles[bar_index].close
        fast_ema = prepared.fast_emas[bar_index]
        slow_ema = prepared.slow_emas[bar_index]
        if fast_ema is not None and slow_ema is not None and fast_ema < slow_ema:
            return ExitSignal(
                symbol=symbol,
                close=close,
                reason="DUAL_EMA_BEARISH_CROSS",
                reference_price=slow_ema,
            )

        return evaluate_atr_ratchet(
            symbol=symbol,
            close=close,
            atr_value=prepared.stop_atrs[bar_index],
            current_stop_price=current_stop_price,
            tick_size=tick_size,
            common_cfg=self._common,
        )

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: DualEmaAdxPrepared,
    ) -> bool:
        if bar_index < 0 or bar_index >= len(candles):
            return False
        trend_ema = prepared.trend_emas[bar_index]
        fast_ema = prepared.fast_emas[bar_index]
        slow_ema = prepared.slow_emas[bar_index]
        adx_val = prepared.adx[bar_index]
        p_di = prepared.plus_di[bar_index]
        m_di = prepared.minus_di[bar_index]
        if (
            trend_ema is None
            or fast_ema is None
            or slow_ema is None
            or adx_val is None
            or p_di is None
            or m_di is None
        ):
            return False
        return (
            candles[bar_index].close > trend_ema
            and fast_ema > slow_ema
            and adx_val >= self._params.adx_threshold
            and p_di > m_di
        )

    def stop_atr_at(self, prepared: DualEmaAdxPrepared, bar_index: int) -> Decimal | None:
        if bar_index < 0 or bar_index >= len(prepared.stop_atrs):
            return None
        return prepared.stop_atrs[bar_index]
