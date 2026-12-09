"""Custom regime-filtered Supertrend + ADX/DI + wide ATR trailing strategy in pure Decimal."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle
from config import CustomStrategyConfig, StrategyCommonConfig
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    evaluate_atr_ratchet,
)
from core.strategies.indicators import (
    compute_adx_series,
    compute_ema_series,
    compute_rsi_series,
    compute_supertrend_series,
    compute_wilder_atr_series,
)


@dataclass(frozen=True)
class CustomPrepared:
    """Precomputed macro EMA, Supertrend, RSI, ADX/DI, and stop ATR series."""

    trend_emas: list[Decimal | None]
    st_lines: list[Decimal | None]
    st_directions: list[int | None]
    rsis: list[Decimal | None]
    adxs: list[Decimal | None]
    plus_dis: list[Decimal | None]
    minus_dis: list[Decimal | None]
    stop_atrs: list[Decimal | None]


class CustomStrategy:
    """Long-only regime-filtered Supertrend strategy with ADX/DI chop gating and wide ATR trailing."""

    def __init__(self, params: CustomStrategyConfig, common: StrategyCommonConfig) -> None:
        self._params = params
        self._common = common

    @property
    def name(self) -> str:
        return "custom"

    @property
    def warmup_bars(self) -> int:
        return max(
            self._params.trend_ema_period,
            self._params.st_atr_period + 2,
            self._params.rsi_period + 1,
            (2 * self._params.adx_period) + 1,
            self._common.atr_period + 1,
        )

    @property
    def common_config(self) -> StrategyCommonConfig:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> CustomPrepared:
        closes = [c.close for c in candles]
        stop_atrs = compute_wilder_atr_series(candles, self._common.atr_period)
        st_lines, st_dirs = compute_supertrend_series(
            candles,
            self._params.st_atr_period,
            self._params.st_multiplier,
            atrs=stop_atrs if self._params.st_atr_period == self._common.atr_period else None,
        )
        adxs, plus_dis, minus_dis = compute_adx_series(candles, self._params.adx_period)
        return CustomPrepared(
            trend_emas=compute_ema_series(closes, self._params.trend_ema_period),
            st_lines=st_lines,
            st_directions=st_dirs,
            rsis=compute_rsi_series(closes, self._params.rsi_period),
            adxs=adxs,
            plus_dis=plus_dis,
            minus_dis=minus_dis,
            stop_atrs=stop_atrs,
        )

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: CustomPrepared,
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
        st_line = prepared.st_lines[bar_index]
        st_dir = prepared.st_directions[bar_index]
        prev_dir = prepared.st_directions[bar_index - 1]
        rsi_val = prepared.rsis[bar_index]
        stop_atr = prepared.stop_atrs[bar_index]

        if (
            trend_ema is None
            or st_line is None
            or st_dir is None
            or rsi_val is None
            or stop_atr is None
            or stop_atr <= Decimal("0")
        ):
            return None

        if st_dir != 1:
            return None
        if self._params.require_fresh_flip and prev_dir == 1:
            return None

        close = candles[bar_index].close
        if close <= trend_ema:
            return None
        if not (self._params.rsi_min <= rsi_val <= self._params.rsi_max):
            return None

        initial_stop = close - (self._common.atr_stop_multiplier * stop_atr)
        if initial_stop <= Decimal("0") or initial_stop >= close:
            return None

        score = (close - st_line) / stop_atr
        adx_val = prepared.adxs[bar_index]
        plus_di = prepared.plus_dis[bar_index]
        minus_di = prepared.minus_dis[bar_index]
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=stop_atr,
            breakout_score=score,
            initial_stop_price=initial_stop,
            metadata={
                "supertrend_line": str(st_line),
                "rsi": str(rsi_val),
                "trend_ema": str(trend_ema),
                "adx": str(adx_val) if adx_val is not None else "",
                "plus_di": str(plus_di) if plus_di is not None else "",
                "minus_di": str(minus_di) if minus_di is not None else "",
            },
        )

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: CustomPrepared,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        if bar_index < 0 or bar_index >= len(candles):
            return None
        close = candles[bar_index].close
        st_dir = prepared.st_directions[bar_index]
        st_line = prepared.st_lines[bar_index]
        if st_dir == -1 and st_line is not None:
            return ExitSignal(
                symbol=symbol,
                close=close,
                reason="CUSTOM_SUPERTREND_BEARISH_FLIP",
                reference_price=st_line,
            )

        trail_mult = self._params.trail_atr_multiplier
        if (
            entry_price is not None
            and initial_stop_price is not None
            and entry_price > initial_stop_price
        ):
            init_risk = entry_price - initial_stop_price
            ref_peak = (
                max(peak_price, close)
                if peak_price is not None
                else max(entry_price, close)
            )
            r_gain = (ref_peak - entry_price) / init_risk
            if r_gain >= self._params.trail_step2_r:
                trail_mult = self._params.trail_step2_atr_multiplier
            elif r_gain >= self._params.trail_step1_r:
                trail_mult = self._params.trail_step1_atr_multiplier

        return evaluate_atr_ratchet(
            symbol=symbol,
            close=close,
            atr_value=prepared.stop_atrs[bar_index],
            current_stop_price=current_stop_price,
            tick_size=tick_size,
            common_cfg=self._common,
            atr_multiplier_override=trail_mult,
        )

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: CustomPrepared,
    ) -> bool:
        if bar_index < 0 or bar_index >= len(candles):
            return False
        trend_ema = prepared.trend_emas[bar_index]
        st_dir = prepared.st_directions[bar_index]
        adx_val = prepared.adxs[bar_index]
        plus_di = prepared.plus_dis[bar_index]
        minus_di = prepared.minus_dis[bar_index]
        if (
            trend_ema is None
            or st_dir != 1
            or adx_val is None
            or plus_di is None
            or minus_di is None
        ):
            return False
        if candles[bar_index].close <= trend_ema:
            return False
        if adx_val < self._params.adx_min:
            return False
        if self._params.require_di_bullish and plus_di <= minus_di:
            return False
        return True

    def stop_atr_at(self, prepared: CustomPrepared, bar_index: int) -> Decimal | None:
        if bar_index < 0 or bar_index >= len(prepared.stop_atrs):
            return None
        return prepared.stop_atrs[bar_index]
