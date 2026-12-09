"""Strictly causal Multi-Timeframe (higher-TF regime + lower-TF entry) helpers."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any, Sequence

from adapters.base import Candle
from core.strategies.base import EntryCandidate, ExitSignal, RatchetSignal, TradingStrategy


def build_regime_index_map(
    entry_candles: Sequence[Candle],
    regime_candles: Sequence[Candle],
) -> list[int | None]:
    """Map each entry candle to the latest closed regime candle with zero lookahead."""
    n_entry = len(entry_candles)
    n_regime = len(regime_candles)
    if n_entry == 0 or n_regime == 0:
        return [None] * n_entry

    mapping: list[int | None] = [None] * n_entry
    regime_idx = 0
    for i, entry_candle in enumerate(entry_candles):
        while (
            regime_idx + 1 < n_regime
            and regime_candles[regime_idx + 1].close_time_ms <= entry_candle.close_time_ms
        ):
            regime_idx += 1
        if regime_candles[regime_idx].close_time_ms <= entry_candle.close_time_ms:
            mapping[i] = regime_idx
    return mapping


def latest_closed_regime_index(
    entry_candle: Candle,
    regime_candles: Sequence[Candle],
) -> int | None:
    """Return index of the latest regime candle closed at or before `entry_candle.close_time_ms`."""
    for j in range(len(regime_candles) - 1, -1, -1):
        if regime_candles[j].close_time_ms <= entry_candle.close_time_ms:
            return j
    return None


def is_regime_bar_close(entry_candle: Candle, regime_candle: Candle) -> bool:
    """Return True when `entry_candle` completes the closed higher-timeframe `regime_candle`."""
    return entry_candle.close_time_ms == regime_candle.close_time_ms


def is_leader_regime_allowed(
    *,
    strategy: TradingStrategy,
    symbol: str,
    leader_regime_enabled: bool,
    leader_regime_symbol: str,
    leader_candles: Sequence[Candle] | None,
    leader_bar_index: int | None,
    leader_prepared: Any,
) -> bool:
    """Return True if leader cross-asset regime gate is disabled, symbol is the leader, or leader is bullish."""
    if not leader_regime_enabled or symbol == leader_regime_symbol:
        return True
    if leader_candles is None or leader_bar_index is None:
        return False
    return strategy.is_regime_bullish(
        candles=leader_candles,
        bar_index=leader_bar_index,
        prepared=leader_prepared,
    )


def evaluate_mtf_entry(
    *,
    strategy: TradingStrategy,
    symbol: str,
    entry_candles: Sequence[Candle],
    entry_bar_index: int,
    entry_prepared: Any,
    regime_candles: Sequence[Candle],
    regime_bar_index: int | None,
    regime_prepared: Any,
    regime_interval: str,
    allow_regime_bar_entry: bool,
    has_open_position: bool,
    cooldown_remaining_bars: int,
) -> EntryCandidate | None:
    """Gate lower-timeframe strategy entry on higher-timeframe regime and anchor stop to higher-timeframe ATR.

    When `allow_regime_bar_entry` is True and `entry_candles[entry_bar_index]` completes a closed
    regime bar, a fresh higher-timeframe entry signal is evaluated first so fresh higher-timeframe
    breakouts/flips are not missed when the lower timeframe already flipped earlier. Otherwise (and on
    intermediate lower-timeframe bars), the lower-timeframe entry signal is evaluated with its stop
    anchored to the higher-timeframe Wilder ATR.
    """
    if (
        has_open_position
        or cooldown_remaining_bars > 0
        or regime_bar_index is None
        or entry_bar_index < 0
        or entry_bar_index >= len(entry_candles)
        or regime_bar_index < 0
        or regime_bar_index >= len(regime_candles)
    ):
        return None

    if not strategy.is_regime_bullish(
        candles=regime_candles,
        bar_index=regime_bar_index,
        prepared=regime_prepared,
    ):
        return None

    regime_atr = strategy.stop_atr_at(regime_prepared, regime_bar_index)
    if regime_atr is None or regime_atr <= Decimal("0"):
        return None

    regime_candle = regime_candles[regime_bar_index]
    entry_candle = entry_candles[entry_bar_index]

    if allow_regime_bar_entry and is_regime_bar_close(entry_candle, regime_candle):
        regime_cand = strategy.evaluate_entry(
            symbol=symbol,
            candles=regime_candles,
            bar_index=regime_bar_index,
            prepared=regime_prepared,
            has_open_position=False,
            cooldown_remaining_bars=0,
        )
        if regime_cand is not None:
            merged_regime_meta = {
                **regime_cand.metadata,
                "mtf_entry_source": "regime_close",
                "mtf_regime_interval": regime_interval,
                "mtf_regime_atr": str(regime_atr),
                "mtf_regime_close_time_ms": str(regime_candle.close_time_ms),
            }
            return replace(regime_cand, metadata=merged_regime_meta)

    cand = strategy.evaluate_entry(
        symbol=symbol,
        candles=entry_candles,
        bar_index=entry_bar_index,
        prepared=entry_prepared,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    if cand is None:
        return None

    initial_stop = cand.close - (strategy.common_config.atr_stop_multiplier * regime_atr)
    if initial_stop <= Decimal("0") or initial_stop >= cand.close:
        return None

    merged_meta = {
        **cand.metadata,
        "mtf_entry_source": "entry_tf",
        "mtf_regime_interval": regime_interval,
        "mtf_regime_atr": str(regime_atr),
        "mtf_regime_close_time_ms": str(regime_candle.close_time_ms),
    }
    return replace(
        cand,
        atr_value=regime_atr,
        initial_stop_price=initial_stop,
        metadata=merged_meta,
    )


def evaluate_mtf_open(
    *,
    strategy: TradingStrategy,
    symbol: str,
    entry_candle: Candle,
    regime_candles: Sequence[Candle],
    regime_bar_index: int | None,
    regime_prepared: Any,
    current_stop_price: Decimal,
    tick_size: Decimal,
    entry_price: Decimal | None = None,
    initial_stop_price: Decimal | None = None,
    peak_price: Decimal | None = None,
) -> ExitSignal | RatchetSignal | None:
    """Evaluate higher-timeframe exits and ATR ratchets strictly on higher-timeframe bar closes."""
    if regime_bar_index is None or regime_bar_index < 0 or regime_bar_index >= len(regime_candles):
        return None
    regime_candle = regime_candles[regime_bar_index]
    if not is_regime_bar_close(entry_candle, regime_candle):
        return None
    return strategy.evaluate_open(
        symbol=symbol,
        candles=regime_candles,
        bar_index=regime_bar_index,
        prepared=regime_prepared,
        current_stop_price=current_stop_price,
        tick_size=tick_size,
        entry_price=entry_price,
        initial_stop_price=initial_stop_price,
        peak_price=peak_price,
    )
