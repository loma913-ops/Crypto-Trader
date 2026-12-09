"""Donchian channel breakout + long-period EMA trend strategy."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle
from config import DonchianEmaConfig, StrategyCommonConfig
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    evaluate_atr_ratchet,
)
from core.strategies.indicators import (
    compute_donchian_high,
    compute_donchian_low,
    compute_ema_series,
    compute_wilder_atr_series,
)


@dataclass(frozen=True)
class DonchianEmaPrepared:
    """Precomputed EMA and ATR series for a symbol."""

    emas: list[Decimal | None]
    atrs: list[Decimal | None]


class DonchianEmaStrategy:
    """Spot Donchian channel breakout filtered by trend EMA with ATR trailing stops."""

    def __init__(self, params: DonchianEmaConfig, common: StrategyCommonConfig) -> None:
        self._params = params
        self._common = common

    @property
    def name(self) -> str:
        return "donchian_ema"

    @property
    def warmup_bars(self) -> int:
        return max(
            self._params.ema_period,
            self._params.donchian_entry_lookback,
            self._common.atr_period + 1,
        )

    @property
    def common_config(self) -> StrategyCommonConfig:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> DonchianEmaPrepared:
        closes = [c.close for c in candles]
        return DonchianEmaPrepared(
            emas=compute_ema_series(closes, self._params.ema_period),
            atrs=compute_wilder_atr_series(candles, self._common.atr_period),
        )

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: DonchianEmaPrepared,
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

        ema_val = prepared.emas[bar_index]
        atr_val = prepared.atrs[bar_index]
        if ema_val is None or atr_val is None or atr_val <= Decimal("0"):
            return None

        prior_high = compute_donchian_high(candles, bar_index, self._params.donchian_entry_lookback)
        if prior_high is None:
            return None

        close = candles[bar_index].close
        if close <= ema_val or close <= prior_high:
            return None

        initial_stop = close - (self._common.atr_stop_multiplier * atr_val)
        if initial_stop <= Decimal("0") or initial_stop >= close:
            return None

        score = (close - prior_high) / atr_val
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=atr_val,
            breakout_score=score,
            initial_stop_price=initial_stop,
            metadata={
                "prior_donchian_high": str(prior_high),
                "ema_value": str(ema_val),
            },
        )

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: DonchianEmaPrepared,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        if bar_index < 0 or bar_index >= len(candles):
            return None
        close = candles[bar_index].close
        prior_low = compute_donchian_low(candles, bar_index, self._params.donchian_exit_lookback)
        if prior_low is not None and close < prior_low:
            return ExitSignal(
                symbol=symbol,
                close=close,
                reason="DONCHIAN_TREND_EXIT",
                reference_price=prior_low,
            )

        return evaluate_atr_ratchet(
            symbol=symbol,
            close=close,
            atr_value=prepared.atrs[bar_index],
            current_stop_price=current_stop_price,
            tick_size=tick_size,
            common_cfg=self._common,
        )

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: DonchianEmaPrepared,
    ) -> bool:
        if bar_index < 0 or bar_index >= len(candles):
            return False
        ema_val = prepared.emas[bar_index]
        if ema_val is None:
            return False
        return candles[bar_index].close > ema_val

    def stop_atr_at(self, prepared: DonchianEmaPrepared, bar_index: int) -> Decimal | None:
        if bar_index < 0 or bar_index >= len(prepared.atrs):
            return None
        return prepared.atrs[bar_index]
