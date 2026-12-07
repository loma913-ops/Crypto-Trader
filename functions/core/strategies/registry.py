"""Registry and factory for instantiating configured trading strategies."""

from __future__ import annotations

from functions.config import StrategyConfig
from functions.core.strategies.base import TradingStrategy
from functions.core.strategies.donchian_ema import DonchianEmaStrategy
from functions.core.strategies.dual_ema_adx import DualEmaAdxStrategy
from functions.core.strategies.ichimoku import IchimokuStrategy
from functions.core.strategies.keltner_breakout import KeltnerBreakoutStrategy
from functions.core.strategies.supertrend_rsi import SupertrendRsiStrategy


def build_strategy(strategy_cfg: StrategyConfig, strategy_name: str | None = None) -> TradingStrategy:
    """Instantiate a TradingStrategy by name (defaulting to strategy_cfg.active_strategy)."""
    name = strategy_name or strategy_cfg.active_strategy
    if name == "donchian_ema":
        return DonchianEmaStrategy(strategy_cfg.donchian_ema, strategy_cfg.common)
    if name == "ichimoku":
        return IchimokuStrategy(strategy_cfg.ichimoku, strategy_cfg.common)
    if name == "keltner_breakout":
        return KeltnerBreakoutStrategy(strategy_cfg.keltner_breakout, strategy_cfg.common)
    if name == "supertrend_rsi":
        return SupertrendRsiStrategy(strategy_cfg.supertrend_rsi, strategy_cfg.common)
    if name == "dual_ema_adx":
        return DualEmaAdxStrategy(strategy_cfg.dual_ema_adx, strategy_cfg.common)
    raise ValueError(f"Unknown trading strategy: {name!r}")


def list_registered_strategies() -> tuple[str, ...]:
    """Return all registered strategy identifiers."""
    return (
        "donchian_ema",
        "ichimoku",
        "keltner_breakout",
        "supertrend_rsi",
        "dual_ema_adx",
    )
