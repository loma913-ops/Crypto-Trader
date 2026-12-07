"""Unit tests for fail-fast TOML configuration loading and validation."""

from decimal import Decimal
from pathlib import Path
import pytest

from functions.config import ConfigError, load_config


def test_load_default_config_succeeds() -> None:
    cfg = load_config()
    assert cfg.exchange.name == "poloniex"
    assert cfg.exchange.watchlist == ("BTC_USDT", "ETH_USDT", "SOL_USDT", "LINK_USDT")
    assert cfg.strategy.active_strategy == "donchian_ema"
    assert cfg.strategy.donchian_ema.ema_period == 200
    assert cfg.strategy.donchian_ema.donchian_entry_lookback == 30
    assert cfg.strategy.common.atr_stop_multiplier == Decimal("3.0")
    assert cfg.strategy.ichimoku.tenkan_period == 20
    assert cfg.strategy.ichimoku.kijun_period == 60
    assert cfg.strategy.ichimoku.senkou_b_period == 120
    assert cfg.strategy.ichimoku.displacement == 30
    assert cfg.risk.risk_per_trade_pct == Decimal("0.010")
    assert cfg.backtest.initial_capital_usdt == Decimal("400.00")
    assert cfg.backtest.report_path == "reports/stage1_summary.md"
    assert cfg.comparison.strategies == (
        "donchian_ema",
        "ichimoku",
        "keltner_breakout",
        "supertrend_rsi",
        "dual_ema_adx",
    )
    assert cfg.comparison.report_path == "reports/strategy_comparison.md"


def test_missing_config_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "does_not_exist.toml")


def test_missing_key_raises_config_error(tmp_path: Path) -> None:
    bad_toml = Path("config/agent_config.toml").read_text(encoding="utf-8").replace(
        "ema_period = 200\n", ""
    )
    bad_file = tmp_path / "bad.toml"
    bad_file.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigError, match="strategy.donchian_ema.ema_period"):
        load_config(bad_file)


def test_watchlist_quote_mismatch_raises_config_error(tmp_path: Path) -> None:
    bad_toml = Path("config/agent_config.toml").read_text(encoding="utf-8").replace(
        '"LINK_USDT"', '"LINK_USDC"'
    )
    bad_file = tmp_path / "bad_pair.toml"
    bad_file.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigError, match="must end with '_USDT'"):
        load_config(bad_file)


def test_invalid_active_strategy_raises_config_error(tmp_path: Path) -> None:
    bad_toml = Path("config/agent_config.toml").read_text(encoding="utf-8").replace(
        'active_strategy = "donchian_ema"', 'active_strategy = "nonexistent"'
    )
    bad_file = tmp_path / "bad_strat.toml"
    bad_file.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigError, match="strategy.active_strategy"):
        load_config(bad_file)


def test_comparison_weights_must_sum_to_one(tmp_path: Path) -> None:
    bad_toml = Path("config/agent_config.toml").read_text(encoding="utf-8").replace(
        'weight_total_return = "0.25"', 'weight_total_return = "0.50"'
    )
    bad_file = tmp_path / "bad_weights.toml"
    bad_file.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigError, match="must sum to 1.0"):
        load_config(bad_file)
