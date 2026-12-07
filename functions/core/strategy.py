"""Facade re-exporting pluggable strategy contracts, indicators, and registry."""

from functions.core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    TradingStrategy,
    evaluate_atr_ratchet,
    rank_entry_candidates,
)
from functions.core.strategies.donchian_ema import DonchianEmaStrategy
from functions.core.strategies.dual_ema_adx import DualEmaAdxStrategy
from functions.core.strategies.ichimoku import IchimokuStrategy, compute_ichimoku_components
from functions.core.strategies.indicators import (
    compute_adx_series,
    compute_donchian_high,
    compute_donchian_low,
    compute_ema_series,
    compute_midpoint_series,
    compute_rsi_series,
    compute_supertrend_series,
    compute_wilder_atr_series,
)
from functions.core.strategies.keltner_breakout import KeltnerBreakoutStrategy
from functions.core.strategies.registry import build_strategy, list_registered_strategies
from functions.core.strategies.supertrend_rsi import SupertrendRsiStrategy

__all__ = [
    "DonchianEmaStrategy",
    "DualEmaAdxStrategy",
    "EntryCandidate",
    "ExitSignal",
    "IchimokuStrategy",
    "KeltnerBreakoutStrategy",
    "RatchetSignal",
    "SupertrendRsiStrategy",
    "TradingStrategy",
    "build_strategy",
    "compute_adx_series",
    "compute_donchian_high",
    "compute_donchian_low",
    "compute_ema_series",
    "compute_ichimoku_components",
    "compute_midpoint_series",
    "compute_rsi_series",
    "compute_supertrend_series",
    "compute_wilder_atr_series",
    "evaluate_atr_ratchet",
    "list_registered_strategies",
    "rank_entry_candidates",
]
