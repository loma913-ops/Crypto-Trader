"""Keltner Channel ATR breakout + macro EMA trend strategy in pure Decimal."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle
from config import KeltnerBreakoutConfig, StrategyCommonConfig
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    evaluate_atr_ratchet,
)
from core.strategies.indicators import (
    compute_ema_series,
    compute_wilder_atr_series,
)


@dataclass(frozen=True)
class KeltnerBreakoutPrepared:
    """Precomputed trend EMA, channel EMA, channel ATR, and stop ATR series."""

    trend_emas: list[Decimal | None]
    channel_emas: list[Decimal | None]
    channel_atrs: list[Decimal | None]
    stop_atrs: list[Decimal | None]


class KeltnerBreakoutStrategy:
    """Long-only Keltner Channel ATR breakout filtered by macro EMA."""

    def __init__(self, params: KeltnerBreakoutConfig, common: StrategyCommonConfig) -> None:
        self._params = params
        self._common = common

    @property
    def name(self) -> str:
        return "keltner_breakout"

    @property
    def warmup_bars(self) -> int:
        return max(
            self._params.trend_ema_period,
            self._params.channel_ema_period,
            self._params.channel_atr_period + 1,
            self._common.atr_period + 1,
        )

    @property
    def common_config(self) -> StrategyCommonConfig:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> KeltnerBreakoutPrepared:
        closes = [c.close for c in candles]
        ch_atrs = compute_wilder_atr_series(candles, self._params.channel_atr_period)
        stop_atrs = (
            ch_atrs
            if self._common.atr_period == self._params.channel_atr_period
            else compute_wilder_atr_series(candles, self._common.atr_period)
        )
        return KeltnerBreakoutPrepared(
            trend_emas=compute_ema_series(closes, self._params.trend_ema_period),
            channel_emas=compute_ema_series(closes, self._params.channel_ema_period),
            channel_atrs=ch_atrs,
            stop_atrs=stop_atrs,
        )

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: KeltnerBreakoutPrepared,
        has_open_position: bool,
        cooldown_remaining_bars: int,
    ) -> EntryCandidate | None:
        if (
            has_open_position
            or cooldown_remaining_bars > 0
            or bar_index < 0
            or bar_index >= len(candles)
        ):
            return None

        trend_ema = prepared.trend_emas[bar_index]
        ch_ema = prepared.channel_emas[bar_index]
        ch_atr = prepared.channel_atrs[bar_index]
        stop_atr = prepared.stop_atrs[bar_index]
        if (
            trend_ema is None
            or ch_ema is None
            or ch_atr is None
            or stop_atr is None
            or ch_atr <= Decimal("0")
            or stop_atr <= Decimal("0")
        ):
            return None

        close = candles[bar_index].close
        upper_band = ch_ema + (self._params.upper_atr_multiplier * ch_atr)
        if close <= trend_ema or close <= upper_band:
            return None

        initial_stop = close - (self._common.atr_stop_multiplier * stop_atr)
        if initial_stop <= Decimal("0") or initial_stop >= close:
            return None

        score = (close - upper_band) / stop_atr
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=stop_atr,
            breakout_score=score,
            initial_stop_price=initial_stop,
            metadata={
                "keltner_upper": str(upper_band),
                "keltner_mid": str(ch_ema),
                "trend_ema": str(trend_ema),
            },
        )

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: KeltnerBreakoutPrepared,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        if bar_index < 0 or bar_index >= len(candles):
            return None
        close = candles[bar_index].close
        ch_ema = prepared.channel_emas[bar_index]
        ch_atr = prepared.channel_atrs[bar_index]
        if ch_ema is not None and ch_atr is not None:
            exit_level = ch_ema - (self._params.exit_atr_multiplier * ch_atr)
            if close < exit_level:
                return ExitSignal(
                    symbol=symbol,
                    close=close,
                    reason="KELTNER_TREND_EXIT",
                    reference_price=exit_level,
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
        prepared: KeltnerBreakoutPrepared,
    ) -> bool:
        if bar_index < 0 or bar_index >= len(candles):
            return False
        trend_ema = prepared.trend_emas[bar_index]
        if trend_ema is None:
            return False
        return candles[bar_index].close > trend_ema

    def stop_atr_at(self, prepared: KeltnerBreakoutPrepared, bar_index: int) -> Decimal | None:
        if bar_index < 0 or bar_index >= len(prepared.stop_atrs):
            return None
        return prepared.stop_atrs[bar_index]
