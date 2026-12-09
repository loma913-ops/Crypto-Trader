"""TradingStrategy protocol, normalized signal models, ranking, and shared ATR ratchet."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, Sequence

from adapters.base import Candle
from config import StrategyCommonConfig


@dataclass(frozen=True)
class EntryCandidate:
    """Validated entry candidate emitted by any TradingStrategy prior to position sizing."""

    symbol: str
    strategy_name: str
    close: Decimal
    atr_value: Decimal
    breakout_score: Decimal
    initial_stop_price: Decimal
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExitSignal:
    """Trend exit signal emitted by a strategy for an open position."""

    symbol: str
    close: Decimal
    reason: str
    reference_price: Decimal


@dataclass(frozen=True)
class RatchetSignal:
    """Trailing stop upward adjustment signal."""

    symbol: str
    current_stop_price: Decimal
    new_stop_price: Decimal


class TradingStrategy(Protocol):
    """Protocol implemented by all pluggable deterministic spot strategies."""

    @property
    def name(self) -> str:
        """Unique strategy identifier matching config/agent_config.toml."""
        ...

    @property
    def warmup_bars(self) -> int:
        """Minimum number of closed bars required before signals are evaluated."""
        ...

    @property
    def common_config(self) -> StrategyCommonConfig:
        """Shared ATR stop, ratchet, and cooldown configuration."""
        ...

    def prepare(self, candles: Sequence[Candle]) -> Any:
        """Precompute causal indicator series for a symbol's candle history."""
        ...

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
        has_open_position: bool,
        cooldown_remaining_bars: int,
    ) -> EntryCandidate | None:
        """Evaluate whether `bar_index` triggers a valid long entry."""
        ...

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | RatchetSignal | None:
        """Evaluate trend exit or ATR trailing stop ratchet for an open position."""
        ...

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
    ) -> bool:
        """Return True when the higher-timeframe bar is in an authorized bullish regime."""
        ...

    def stop_atr_at(self, prepared: Any, bar_index: int) -> Decimal | None:
        """Return the precomputed Wilder stop ATR at `bar_index`, or None if unavailable."""
        ...


def evaluate_atr_ratchet(
    *,
    symbol: str,
    close: Decimal,
    atr_value: Decimal | None,
    current_stop_price: Decimal,
    tick_size: Decimal,
    common_cfg: StrategyCommonConfig,
    atr_multiplier_override: Decimal | None = None,
) -> RatchetSignal | None:
    """Evaluate unified upward-only ATR trailing stop ratchet."""
    if atr_value is None or atr_value <= Decimal("0"):
        return None

    multiplier = (
        atr_multiplier_override
        if atr_multiplier_override is not None
        else common_cfg.atr_stop_multiplier
    )
    candidate_stop = close - (multiplier * atr_value)
    if candidate_stop <= current_stop_price:
        return None

    min_pct_delta = current_stop_price * common_cfg.stop_ratchet_min_pct
    min_tick_delta = tick_size * Decimal(common_cfg.stop_ratchet_min_ticks)
    min_required_delta = max(min_pct_delta, min_tick_delta)

    if (candidate_stop - current_stop_price) >= min_required_delta:
        return RatchetSignal(
            symbol=symbol,
            current_stop_price=current_stop_price,
            new_stop_price=candidate_stop,
        )
    return None


def rank_entry_candidates(
    candidates: Sequence[EntryCandidate],
    watchlist_order: Sequence[str],
) -> list[EntryCandidate]:
    """Rank candidates descending by risk-adjusted breakout score, tie-broken by watchlist order."""
    order_index = {symbol: idx for idx, symbol in enumerate(watchlist_order)}
    return sorted(
        candidates,
        key=lambda c: (-c.breakout_score, order_index.get(c.symbol, len(order_index))),
    )
