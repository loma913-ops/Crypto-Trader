"""Parabolic SAR + macro EMA low-DOF trend-following strategy in pure Decimal."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle
from config import ParabolicSarConfig, StrategyCommonConfig
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    evaluate_atr_ratchet,
)
from core.strategies.indicators import (
    compute_ema_series,
    compute_parabolic_sar_series,
    compute_wilder_atr_series,
)


@dataclass(frozen=True)
class ParabolicSarPrepared:
    """Precomputed macro EMA, Parabolic SAR value/direction, and stop ATR series."""

    trend_emas: list[Decimal | None]
    sar_values: list[Decimal | None]
    sar_directions: list[int | None]
    stop_atrs: list[Decimal | None]


class ParabolicSarStrategy:
    """Long-only Parabolic SAR trend-following control strategy filtered by macro EMA."""

    def __init__(self, params: ParabolicSarConfig, common: StrategyCommonConfig) -> None:
        self._params = params
        self._common = common

    @property
    def name(self) -> str:
        return "parabolic_sar"

    @property
    def warmup_bars(self) -> int:
        return max(self._params.trend_ema_period, 3, self._common.atr_period + 1)

    @property
    def common_config(self) -> StrategyCommonConfig:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> ParabolicSarPrepared:
        closes = [c.close for c in candles]
        sar_values, sar_directions = compute_parabolic_sar_series(
            candles,
            self._params.af_start,
            self._params.af_step,
            self._params.af_max,
        )
        return ParabolicSarPrepared(
            trend_emas=compute_ema_series(closes, self._params.trend_ema_period),
            sar_values=sar_values,
            sar_directions=sar_directions,
            stop_atrs=compute_wilder_atr_series(candles, self._common.atr_period),
        )

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: ParabolicSarPrepared,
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
        sar_val = prepared.sar_values[bar_index]
        sar_dir = prepared.sar_directions[bar_index]
        prev_dir = prepared.sar_directions[bar_index - 1]
        stop_atr = prepared.stop_atrs[bar_index]

        if (
            trend_ema is None
            or sar_val is None
            or sar_dir is None
            or stop_atr is None
            or stop_atr <= Decimal("0")
        ):
            return None

        if sar_dir != 1:
            return None
        if self._params.require_fresh_flip and prev_dir == 1:
            return None

        close = candles[bar_index].close
        if close <= trend_ema:
            return None

        initial_stop = close - (self._common.atr_stop_multiplier * stop_atr)
        if self._params.use_sar_as_trailing_stop and sar_val < close:
            initial_stop = max(initial_stop, sar_val)
        if initial_stop <= Decimal("0") or initial_stop >= close:
            return None

        score = (close - sar_val) / stop_atr
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=stop_atr,
            breakout_score=score,
            initial_stop_price=initial_stop,
            metadata={
                "sar": str(sar_val),
                "trend_ema": str(trend_ema),
            },
        )

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: ParabolicSarPrepared,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        if bar_index < 0 or bar_index >= len(candles):
            return None

        close = candles[bar_index].close
        sar_dir = prepared.sar_directions[bar_index]
        sar_val = prepared.sar_values[bar_index]
        if sar_dir == -1 and sar_val is not None:
            return ExitSignal(
                symbol=symbol,
                close=close,
                reason="PSAR_BEARISH_FLIP",
                reference_price=sar_val,
            )

        stop_atr = prepared.stop_atrs[bar_index]
        if not self._params.use_sar_as_trailing_stop:
            return evaluate_atr_ratchet(
                symbol=symbol,
                close=close,
                atr_value=stop_atr,
                current_stop_price=current_stop_price,
                tick_size=tick_size,
                common_cfg=self._common,
            )

        atr_candidate: Decimal | None = None
        if stop_atr is not None and stop_atr > Decimal("0"):
            atr_candidate = close - (self._common.atr_stop_multiplier * stop_atr)

        sar_candidate: Decimal | None = (
            sar_val if (sar_val is not None and sar_val < close) else None
        )
        if atr_candidate is not None and sar_candidate is not None:
            candidate_stop = max(atr_candidate, sar_candidate)
        else:
            candidate_stop = atr_candidate if atr_candidate is not None else sar_candidate

        if candidate_stop is None or candidate_stop <= current_stop_price:
            return None

        min_pct_delta = current_stop_price * self._common.stop_ratchet_min_pct
        min_tick_delta = tick_size * Decimal(self._common.stop_ratchet_min_ticks)
        min_required_delta = max(min_pct_delta, min_tick_delta)
        if (candidate_stop - current_stop_price) >= min_required_delta:
            return RatchetSignal(
                symbol=symbol,
                current_stop_price=current_stop_price,
                new_stop_price=candidate_stop,
            )
        return None

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: ParabolicSarPrepared,
    ) -> bool:
        if bar_index < 0 or bar_index >= len(candles):
            return False
        trend_ema = prepared.trend_emas[bar_index]
        sar_dir = prepared.sar_directions[bar_index]
        if trend_ema is None or sar_dir != 1:
            return False
        return candles[bar_index].close > trend_ema

    def stop_atr_at(self, prepared: ParabolicSarPrepared, bar_index: int) -> Decimal | None:
        if bar_index < 0 or bar_index >= len(prepared.stop_atrs):
            return None
        return prepared.stop_atrs[bar_index]
