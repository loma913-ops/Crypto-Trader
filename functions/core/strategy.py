"""Facade re-exporting pluggable strategy contracts, indicators, and registry."""

from core.strategies.base import (
    EntryCandidate,
    ExitSignal,
    RatchetSignal,
    TradingStrategy,
    evaluate_atr_ratchet,
    rank_entry_candidates,
)
from core.strategies.custom import CustomStrategy
from core.strategies.donchian_ema import DonchianEmaStrategy
from core.strategies.dual_ema_adx import DualEmaAdxStrategy
from core.strategies.ichimoku import IchimokuStrategy, compute_ichimoku_components
from core.strategies.indicators import (
    compute_adx_series,
    compute_donchian_high,
    compute_donchian_low,
    compute_ema_series,
    compute_midpoint_series,
    compute_parabolic_sar_series,
    compute_rsi_series,
    compute_supertrend_series,
    compute_wilder_atr_series,
)
from core.strategies.keltner_breakout import KeltnerBreakoutStrategy
from core.strategies.mtf import (
    build_regime_index_map,
    evaluate_mtf_entry,
    evaluate_mtf_open,
    is_leader_regime_allowed,
    is_regime_bar_close,
    latest_closed_regime_index,
)
from core.strategies.parabolic_sar import ParabolicSarStrategy
from core.strategies.registry import build_strategy, list_registered_strategies
from core.strategies.supertrend_rsi import SupertrendRsiStrategy

__all__ = [
    "CustomStrategy",
    "DonchianEmaStrategy",
    "DualEmaAdxStrategy",
    "EntryCandidate",
    "ExitSignal",
    "IchimokuStrategy",
    "KeltnerBreakoutStrategy",
    "ParabolicSarStrategy",
    "RatchetSignal",
    "SupertrendRsiStrategy",
    "TradingStrategy",
    "build_regime_index_map",
    "build_strategy",
    "compute_adx_series",
    "compute_donchian_high",
    "compute_donchian_low",
    "compute_ema_series",
    "compute_ichimoku_components",
    "compute_midpoint_series",
    "compute_parabolic_sar_series",
    "compute_rsi_series",
    "compute_supertrend_series",
    "compute_wilder_atr_series",
    "evaluate_atr_ratchet",
    "evaluate_mtf_entry",
    "evaluate_mtf_open",
    "is_leader_regime_allowed",
    "is_regime_bar_close",
    "latest_closed_regime_index",
    "list_registered_strategies",
    "rank_entry_candidates",
]
