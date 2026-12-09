"""Strictly causal Ichimoku Kinko Hyo long-only spot crypto strategy in pure Decimal."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from adapters.base import Candle
from config import IchimokuConfig, StrategyCommonConfig
from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    evaluate_atr_ratchet,
)
from core.strategies.indicators import (
    compute_midpoint_series,
    compute_wilder_atr_series,
)


@dataclass(frozen=True)
class IchimokuPrepared:
    """Precomputed causal Ichimoku components and ATR series for a symbol."""

    tenkan: list[Decimal | None]
    kijun: list[Decimal | None]
    future_span_a: list[Decimal | None]
    future_span_b: list[Decimal | None]
    current_span_a: list[Decimal | None]
    current_span_b: list[Decimal | None]
    atrs: list[Decimal | None]


def compute_ichimoku_components(
    candles: Sequence[Candle],
    params: IchimokuConfig,
    atr_period: int,
) -> IchimokuPrepared:
    """Compute all Ichimoku lines causally (current Kumo uses bars shifted back by displacement)."""
    n = len(candles)
    tenkan = compute_midpoint_series(candles, params.tenkan_period)
    kijun = compute_midpoint_series(candles, params.kijun_period)
    future_span_b = compute_midpoint_series(candles, params.senkou_b_period)

    two = Decimal("2")
    future_span_a: list[Decimal | None] = [None] * n
    for idx in range(n):
        tenkan_val = tenkan[idx]
        kijun_val = kijun[idx]
        if tenkan_val is not None and kijun_val is not None:
            future_span_a[idx] = (tenkan_val + kijun_val) / two

    disp = params.displacement
    current_span_a: list[Decimal | None] = [None] * n
    current_span_b: list[Decimal | None] = [None] * n
    for idx in range(disp, n):
        current_span_a[idx] = future_span_a[idx - disp]
        current_span_b[idx] = future_span_b[idx - disp]

    atrs = compute_wilder_atr_series(candles, atr_period)
    return IchimokuPrepared(
        tenkan=tenkan,
        kijun=kijun,
        future_span_a=future_span_a,
        future_span_b=future_span_b,
        current_span_a=current_span_a,
        current_span_b=current_span_b,
        atrs=atrs,
    )


class IchimokuStrategy:
    """Long-only Ichimoku Cloud trend-following strategy with unified ATR stops."""

    def __init__(self, params: IchimokuConfig, common: StrategyCommonConfig) -> None:
        self._params = params
        self._common = common

    @property
    def name(self) -> str:
        return "ichimoku"

    @property
    def warmup_bars(self) -> int:
        return max(
            self._params.senkou_b_period + self._params.displacement,
            self._common.atr_period + 1,
        )

    @property
    def common_config(self) -> StrategyCommonConfig:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> IchimokuPrepared:
        return compute_ichimoku_components(candles, self._params, self._common.atr_period)

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: IchimokuPrepared,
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

        tenkan_val = prepared.tenkan[bar_index]
        kijun_val = prepared.kijun[bar_index]
        cur_a = prepared.current_span_a[bar_index]
        cur_b = prepared.current_span_b[bar_index]
        fut_a = prepared.future_span_a[bar_index]
        fut_b = prepared.future_span_b[bar_index]
        atr_val = prepared.atrs[bar_index]

        if (
            tenkan_val is None
            or kijun_val is None
            or cur_a is None
            or cur_b is None
            or atr_val is None
            or atr_val <= Decimal("0")
        ):
            return None

        close = candles[bar_index].close
        kumo_top = max(cur_a, cur_b)
        kumo_bottom = min(cur_a, cur_b)

        # Core Ichimoku bullish alignment: price above current cloud and Tenkan > Kijun
        if close <= kumo_top or tenkan_val <= kijun_val:
            return None

        if self._params.require_bullish_future_kumo:
            if fut_a is None or fut_b is None or fut_a <= fut_b:
                return None

        if self._params.require_chikou_above_price:
            past_idx = bar_index - self._params.displacement
            if past_idx < 0 or close <= candles[past_idx].close:
                return None

        initial_stop = close - (self._common.atr_stop_multiplier * atr_val)
        if initial_stop <= Decimal("0") or initial_stop >= close:
            return None

        score = (close - kumo_top) / atr_val
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=atr_val,
            breakout_score=score,
            initial_stop_price=initial_stop,
            metadata={
                "tenkan": str(tenkan_val),
                "kijun": str(kijun_val),
                "kumo_top": str(kumo_top),
                "kumo_bottom": str(kumo_bottom),
            },
        )

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: IchimokuPrepared,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        if bar_index < 0 or bar_index >= len(candles):
            return None
        close = candles[bar_index].close
        tenkan_val = prepared.tenkan[bar_index]
        kijun_val = prepared.kijun[bar_index]
        cur_a = prepared.current_span_a[bar_index]
        cur_b = prepared.current_span_b[bar_index]

        mode = self._params.exit_mode
        if mode == "kijun_cross":
            if kijun_val is not None and close < kijun_val:
                return ExitSignal(
                    symbol=symbol,
                    close=close,
                    reason="ICHIMOKU_KIJUN_CROSS",
                    reference_price=kijun_val,
                )
        elif mode == "kumo_break":
            if cur_a is not None and cur_b is not None:
                kumo_bottom = min(cur_a, cur_b)
                if close < kumo_bottom:
                    return ExitSignal(
                        symbol=symbol,
                        close=close,
                        reason="ICHIMOKU_KUMO_BREAK",
                        reference_price=kumo_bottom,
                    )
        elif mode == "tk_cross":
            if tenkan_val is not None and kijun_val is not None and tenkan_val < kijun_val:
                return ExitSignal(
                    symbol=symbol,
                    close=close,
                    reason="ICHIMOKU_TK_CROSS",
                    reference_price=kijun_val,
                )
        else:
            raise ValueError(f"Unsupported Ichimoku exit_mode: {mode!r}")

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
        prepared: IchimokuPrepared,
    ) -> bool:
        if bar_index < 0 or bar_index >= len(candles):
            return False
        tenkan_val = prepared.tenkan[bar_index]
        kijun_val = prepared.kijun[bar_index]
        cur_a = prepared.current_span_a[bar_index]
        cur_b = prepared.current_span_b[bar_index]
        if tenkan_val is None or kijun_val is None or cur_a is None or cur_b is None:
            return False

        close = candles[bar_index].close
        kumo_top = max(cur_a, cur_b)
        if close <= kumo_top or tenkan_val <= kijun_val:
            return False

        if self._params.require_bullish_future_kumo:
            fut_a = prepared.future_span_a[bar_index]
            fut_b = prepared.future_span_b[bar_index]
            if fut_a is None or fut_b is None or fut_a <= fut_b:
                return False

        if self._params.require_chikou_above_price:
            past_idx = bar_index - self._params.displacement
            if past_idx < 0 or close <= candles[past_idx].close:
                return False

        return True

    def stop_atr_at(self, prepared: IchimokuPrepared, bar_index: int) -> Decimal | None:
        if bar_index < 0 or bar_index >= len(prepared.atrs):
            return None
        return prepared.atrs[bar_index]
