"""Shared pure-Python Decimal technical indicators."""

from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from adapters.base import Candle


def compute_ema_series(closes: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """Compute an Exponential Moving Average series in pure Decimal."""
    if period < 1:
        raise ValueError(f"EMA period must be >= 1, got {period}")
    n = len(closes)
    result: list[Decimal | None] = [None] * n
    if n < period:
        return result

    sma = sum(closes[:period], Decimal("0")) / Decimal(period)
    result[period - 1] = sma
    k = Decimal("2") / Decimal(period + 1)
    one_minus_k = Decimal("1") - k

    prev = sma
    for idx in range(period, n):
        curr = (closes[idx] * k) + (prev * one_minus_k)
        result[idx] = curr
        prev = curr
    return result


def compute_wilder_atr_series(candles: Sequence[Candle], period: int) -> list[Decimal | None]:
    """Compute Wilder's Average True Range series in pure Decimal."""
    if period < 1:
        raise ValueError(f"ATR period must be >= 1, got {period}")
    n = len(candles)
    result: list[Decimal | None] = [None] * n
    if n <= period:
        return result

    true_ranges: list[Decimal] = [Decimal("0")] * n
    for idx in range(1, n):
        high = candles[idx].high
        low = candles[idx].low
        prev_close = candles[idx - 1].close
        true_ranges[idx] = max(
            high - low,
            abs(high - prev_close),
            abs(low - prev_close),
        )

    first_atr = sum(true_ranges[1 : period + 1], Decimal("0")) / Decimal(period)
    result[period] = first_atr

    period_dec = Decimal(period)
    prev_weight = Decimal(period - 1)
    prev_atr = first_atr
    for idx in range(period + 1, n):
        curr_atr = ((prev_atr * prev_weight) + true_ranges[idx]) / period_dec
        result[idx] = curr_atr
        prev_atr = curr_atr
    return result


def compute_donchian_high(candles: Sequence[Candle], end_index: int, lookback: int) -> Decimal | None:
    """Return the highest high of the prior `lookback` closed candles before `end_index`."""
    if lookback < 1 or end_index < lookback or end_index >= len(candles):
        return None
    window = candles[end_index - lookback : end_index]
    return max(c.high for c in window)


def compute_donchian_low(candles: Sequence[Candle], end_index: int, lookback: int) -> Decimal | None:
    """Return the lowest low of the prior `lookback` closed candles before `end_index`."""
    if lookback < 1 or end_index < lookback or end_index >= len(candles):
        return None
    window = candles[end_index - lookback : end_index]
    return min(c.low for c in window)


def compute_midpoint_series(candles: Sequence[Candle], period: int) -> list[Decimal | None]:
    """Compute rolling (highest_high + lowest_low) / 2 inclusive of current bar in Decimal."""
    if period < 1:
        raise ValueError(f"Midpoint period must be >= 1, got {period}")
    n = len(candles)
    result: list[Decimal | None] = [None] * n
    if n < period:
        return result

    two = Decimal("2")
    for idx in range(period - 1, n):
        window = candles[idx - period + 1 : idx + 1]
        highest = max(c.high for c in window)
        lowest = min(c.low for c in window)
        result[idx] = (highest + lowest) / two
    return result


def compute_rsi_series(closes: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """Compute Wilder's Relative Strength Index (0 to 100) in pure Decimal."""
    if period < 1:
        raise ValueError(f"RSI period must be >= 1, got {period}")
    n = len(closes)
    result: list[Decimal | None] = [None] * n
    if n <= period:
        return result

    zero = Decimal("0")
    hundred = Decimal("100")
    fifty = Decimal("50")
    one = Decimal("1")
    period_dec = Decimal(period)
    prev_weight = Decimal(period - 1)

    gains: list[Decimal] = [zero] * n
    losses: list[Decimal] = [zero] * n
    for idx in range(1, n):
        delta = closes[idx] - closes[idx - 1]
        if delta > zero:
            gains[idx] = delta
        elif delta < zero:
            losses[idx] = -delta

    avg_gain = sum(gains[1 : period + 1], zero) / period_dec
    avg_loss = sum(losses[1 : period + 1], zero) / period_dec

    def _compute_rsi_value(avg_gain_value: Decimal, avg_loss_value: Decimal) -> Decimal:
        if avg_loss_value == zero:
            return hundred if avg_gain_value > zero else fifty
        rs = avg_gain_value / avg_loss_value
        return hundred - (hundred / (one + rs))

    result[period] = _compute_rsi_value(avg_gain, avg_loss)
    for idx in range(period + 1, n):
        avg_gain = ((avg_gain * prev_weight) + gains[idx]) / period_dec
        avg_loss = ((avg_loss * prev_weight) + losses[idx]) / period_dec
        result[idx] = _compute_rsi_value(avg_gain, avg_loss)
    return result


def compute_supertrend_series(
    candles: Sequence[Candle],
    atr_period: int,
    multiplier: Decimal,
    *,
    atrs: Sequence[Decimal | None] | None = None,
) -> tuple[list[Decimal | None], list[int | None]]:
    """Compute strictly causal Supertrend line and direction (+1 bullish, -1 bearish)."""
    if multiplier <= Decimal("0"):
        raise ValueError(f"Supertrend multiplier must be > 0, got {multiplier}")
    n = len(candles)
    lines: list[Decimal | None] = [None] * n
    directions: list[int | None] = [None] * n
    if atrs is not None:
        if len(atrs) != n:
            raise ValueError(f"Precomputed ATR length {len(atrs)} does not match candle count {n}")
        atr_series = atrs
    else:
        atr_series = compute_wilder_atr_series(candles, atr_period)

    two = Decimal("2")
    prev_final_upper: Decimal | None = None
    prev_final_lower: Decimal | None = None
    prev_dir: int | None = None

    for idx in range(n):
        atr_val = atr_series[idx]
        if atr_val is None:
            continue

        hl2 = (candles[idx].high + candles[idx].low) / two
        basic_upper = hl2 + (multiplier * atr_val)
        basic_lower = hl2 - (multiplier * atr_val)
        close = candles[idx].close

        if prev_dir is None or prev_final_upper is None or prev_final_lower is None:
            final_upper = basic_upper
            final_lower = basic_lower
            direction = 1 if close >= hl2 else -1
        else:
            prev_close = candles[idx - 1].close
            final_upper = (
                basic_upper
                if (basic_upper < prev_final_upper or prev_close > prev_final_upper)
                else prev_final_upper
            )
            final_lower = (
                basic_lower
                if (basic_lower > prev_final_lower or prev_close < prev_final_lower)
                else prev_final_lower
            )
            if prev_dir == 1:
                direction = -1 if close < final_lower else 1
            else:
                direction = 1 if close > final_upper else -1

        lines[idx] = final_lower if direction == 1 else final_upper
        directions[idx] = direction
        prev_final_upper = final_upper
        prev_final_lower = final_lower
        prev_dir = direction

    return lines, directions


def compute_adx_series(
    candles: Sequence[Candle],
    period: int,
) -> tuple[list[Decimal | None], list[Decimal | None], list[Decimal | None]]:
    """Compute Wilder's ADX, +DI, and -DI series in pure Decimal."""
    if period < 2:
        raise ValueError(f"ADX period must be >= 2, got {period}")
    n = len(candles)
    adx_out: list[Decimal | None] = [None] * n
    plus_di_out: list[Decimal | None] = [None] * n
    minus_di_out: list[Decimal | None] = [None] * n
    if n <= period:
        return adx_out, plus_di_out, minus_di_out

    zero = Decimal("0")
    hundred = Decimal("100")
    period_dec = Decimal(period)
    prev_weight = Decimal(period - 1)

    tr_list: list[Decimal] = [zero] * n
    plus_dm_list: list[Decimal] = [zero] * n
    minus_dm_list: list[Decimal] = [zero] * n

    for idx in range(1, n):
        high = candles[idx].high
        low = candles[idx].low
        prev_high = candles[idx - 1].high
        prev_low = candles[idx - 1].low
        prev_close = candles[idx - 1].close

        tr_list[idx] = max(high - low, abs(high - prev_close), abs(low - prev_close))
        up_move = high - prev_high
        down_move = prev_low - low
        if up_move > down_move and up_move > zero:
            plus_dm_list[idx] = up_move
        elif down_move > up_move and down_move > zero:
            minus_dm_list[idx] = down_move

    smooth_tr = sum(tr_list[1 : period + 1], zero)
    smooth_plus = sum(plus_dm_list[1 : period + 1], zero)
    smooth_minus = sum(minus_dm_list[1 : period + 1], zero)

    dx_list: list[Decimal | None] = [None] * n
    for idx in range(period, n):
        if idx > period:
            smooth_tr = smooth_tr - (smooth_tr / period_dec) + tr_list[idx]
            smooth_plus = smooth_plus - (smooth_plus / period_dec) + plus_dm_list[idx]
            smooth_minus = smooth_minus - (smooth_minus / period_dec) + minus_dm_list[idx]

        p_di = (hundred * smooth_plus / smooth_tr) if smooth_tr > zero else zero
        m_di = (hundred * smooth_minus / smooth_tr) if smooth_tr > zero else zero
        plus_di_out[idx] = p_di
        minus_di_out[idx] = m_di

        di_sum = p_di + m_di
        dx_list[idx] = (hundred * abs(p_di - m_di) / di_sum) if di_sum > zero else zero

    first_adx_idx = (2 * period) - 1
    if n > first_adx_idx:
        dx_seed = [dx_list[i] for i in range(period, first_adx_idx + 1)]
        adx_val = sum((d for d in dx_seed if d is not None), zero) / period_dec
        adx_out[first_adx_idx] = adx_val
        for idx in range(first_adx_idx + 1, n):
            dx_curr = dx_list[idx]
            if dx_curr is not None:
                adx_val = ((adx_val * prev_weight) + dx_curr) / period_dec
                adx_out[idx] = adx_val

    return adx_out, plus_di_out, minus_di_out


def compute_parabolic_sar_series(
    candles: Sequence[Candle],
    af_start: Decimal,
    af_step: Decimal,
    af_max: Decimal,
) -> tuple[list[Decimal | None], list[int | None]]:
    """Compute strictly causal Wilder Parabolic SAR values and directions (+1 bullish, -1 bearish)."""
    zero = Decimal("0")
    one = Decimal("1")
    if af_start <= zero or af_start > af_max or af_max > one:
        raise ValueError(
            f"Require 0 < af_start <= af_max <= 1, got af_start={af_start}, af_max={af_max}"
        )
    if af_step <= zero or af_step > one:
        raise ValueError(f"Require 0 < af_step <= 1, got {af_step}")

    n = len(candles)
    sar_out: list[Decimal | None] = [None] * n
    dir_out: list[int | None] = [None] * n
    if n < 2:
        return sar_out, dir_out

    if candles[1].close >= candles[0].close:
        direction = 1
        sar = candles[0].low
        ep = max(candles[0].high, candles[1].high)
    else:
        direction = -1
        sar = candles[0].high
        ep = min(candles[0].low, candles[1].low)
    af = af_start

    sar_out[1] = sar
    dir_out[1] = direction

    for idx in range(2, n):
        next_sar = sar + (af * (ep - sar))
        if direction == 1:
            next_sar = min(next_sar, candles[idx - 1].low, candles[idx - 2].low)
            if candles[idx].low < next_sar:
                direction = -1
                sar = ep
                ep = candles[idx].low
                af = af_start
            else:
                sar = next_sar
                if candles[idx].high > ep:
                    ep = candles[idx].high
                    af = min(af_max, af + af_step)
        else:
            next_sar = max(next_sar, candles[idx - 1].high, candles[idx - 2].high)
            if candles[idx].high > next_sar:
                direction = 1
                sar = ep
                ep = candles[idx].high
                af = af_start
            else:
                sar = next_sar
                if candles[idx].low < ep:
                    ep = candles[idx].low
                    af = min(af_max, af + af_step)

        sar_out[idx] = sar
        dir_out[idx] = direction

    return sar_out, dir_out
