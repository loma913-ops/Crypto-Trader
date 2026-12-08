"""Unit tests for fail-fast TOML configuration loading and validation."""

from decimal import Decimal
from pathlib import Path
import pytest

from config import ConfigError, load_config


def test_load_default_config_succeeds() -> None:
    cfg = load_config()
    assert cfg.exchange.name == "poloniex"
    assert cfg.exchange.watchlist == ("BTC_USDT", "ETH_USDT", "SOL_USDT", "LINK_USDT")
    assert cfg.exchange.candle_interval == "HOUR_1"
    assert cfg.exchange.candle_interval_seconds == 3600
    assert cfg.strategy.active_strategy == "supertrend_rsi"
    assert cfg.firebase.region == "europe-west4"
    assert cfg.firebase.schedule_cron == "1 * * * *"
    assert cfg.firebase.max_instances == 1
    assert cfg.paper.initial_capital_usdt == Decimal("400.00")
    assert cfg.llm.model_id == "gemini-3.8-flash"
    assert cfg.news.min_successful_feeds == 1
    assert len(cfg.news.feeds) == 4
    assert cfg.exchange.orderbook_depth_limit == 5
    assert cfg.execution.smart_order_retry_delay_seconds == 0.5
    assert cfg.news.rate_limit_429_cooldown_seconds == 2.0
    assert cfg.telegram.daily_heartbeat_utc_hour == 0
    assert cfg.telegram.llm_history_limit == 3
    assert cfg.telegram.llm_stats_sample_limit == 50
    assert cfg.strategy.donchian_ema.ema_period == 200
    assert cfg.strategy.donchian_ema.donchian_entry_lookback == 30
    assert cfg.strategy.common.atr_stop_multiplier == Decimal("3.0")
    assert cfg.strategy.ichimoku.tenkan_period == 20
    assert cfg.strategy.ichimoku.kijun_period == 60
    assert cfg.strategy.ichimoku.senkou_b_period == 120
    assert cfg.strategy.ichimoku.displacement == 30
    assert cfg.risk.risk_per_trade_pct == Decimal("0.010")
    assert cfg.backtest.initial_capital_usdt == Decimal("400.00")
    assert cfg.backtest.report_path == "reports/strategy_backtest_summary.md"
    assert cfg.backtest.walk_forward_train_days == 180
    assert cfg.backtest.walk_forward_test_days == 90
    assert cfg.backtest.walk_forward_step_days == 90
    assert cfg.backtest.walk_forward_train_bars == 4320
    assert cfg.backtest.walk_forward_test_bars == 2160
    assert cfg.backtest.walk_forward_step_bars == 2160
    assert cfg.backtest.no_loss_profit_factor_cap == Decimal("999.99")
    assert cfg.backtest.sensitivity_top_n == 5
    assert cfg.backtest.min_viable_canary_trades == 5
    assert cfg.comparison.strategies == (
        "donchian_ema",
        "ichimoku",
        "keltner_breakout",
        "supertrend_rsi",
        "dual_ema_adx",
    )
    assert cfg.comparison.report_path == "reports/strategy_comparison.md"
    assert cfg.comparison.profit_factor_cap == Decimal("5.0")
    assert cfg.optimizer.calmar_score_min == Decimal("-2.0")
    assert cfg.optimizer.calmar_score_max == Decimal("5.0")
    assert cfg.optimizer.profit_factor_score_max == Decimal("4.0")
    assert cfg.optimizer.caution_max_holdout_drawdown_pct == Decimal("25.0")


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
        'active_strategy = "supertrend_rsi"', 'active_strategy = "nonexistent"'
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


def test_missing_stage2_section_or_bad_news_feed_raises_config_error(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")
    no_llm = raw_toml.replace("[llm]", "[llm_disabled]")
    bad_llm_file = tmp_path / "no_llm.toml"
    bad_llm_file.write_text(no_llm, encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\[llm\]"):
        load_config(bad_llm_file)

    bad_url = raw_toml.replace(
        'url = "https://www.coindesk.com/arc/outboundfeeds/rss/"',
        'url = "ftp://invalid.example.com/rss"',
    )
    bad_url_file = tmp_path / "bad_url.toml"
    bad_url_file.write_text(bad_url, encoding="utf-8")
    with pytest.raises(ConfigError, match="http\\(s\\) URL"):
        load_config(bad_url_file)

    bad_min_feeds = raw_toml.replace("min_successful_feeds = 1", "min_successful_feeds = 99")
    bad_min_file = tmp_path / "bad_min.toml"
    bad_min_file.write_text(bad_min_feeds, encoding="utf-8")
    with pytest.raises(ConfigError, match="min_successful_feeds"):
        load_config(bad_min_file)

    nan_float = raw_toml.replace("temperature = 0.0", "temperature = nan")
    nan_file = tmp_path / "nan_float.toml"
    nan_file.write_text(nan_float, encoding="utf-8")
    with pytest.raises(ConfigError, match="must be finite"):
        load_config(nan_file)


def test_extended_fail_fast_config_invariants(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")

    cases = [
        ("orderbook_depth_limit = 5", "orderbook_depth_limit = 7", "orderbook_depth_limit"),
        ('"LINK_USDT"', '"BTC_USDT"', "Duplicate entries in exchange.watchlist"),
        ('schedule_timezone = "UTC"', 'schedule_timezone = "Mars/Olympus"', "schedule_timezone"),
        ("max_retry_delay_seconds = 30.0", "max_retry_delay_seconds = 0.5", "max_retry_delay_seconds"),
        ("donchian_exit_lookback = 10", "donchian_exit_lookback = 30", "donchian_exit_lookback"),
        ("llm_stats_sample_limit = 50", "llm_stats_sample_limit = 1", "llm_stats_sample_limit"),
        ("orderbook_depth_limit = 5\n", "", "exchange.orderbook_depth_limit"),
    ]
    for idx, (old, new, pattern) in enumerate(cases):
        bad_file = tmp_path / f"bad_inv_{idx}.toml"
        bad_file.write_text(raw_toml.replace(old, new, 1), encoding="utf-8")
        with pytest.raises(ConfigError, match=pattern):
            load_config(bad_file)


def test_timeframe_switch_derives_seconds_and_walk_forward_bars(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")

    h4_file = tmp_path / "h4.toml"
    h4_file.write_text(raw_toml.replace('candle_interval = "HOUR_1"', 'candle_interval = "HOUR_4"'), encoding="utf-8")
    h4_cfg = load_config(h4_file)
    assert h4_cfg.exchange.candle_interval == "HOUR_4"
    assert h4_cfg.exchange.candle_interval_seconds == 14400
    assert h4_cfg.backtest.walk_forward_train_bars == 1080
    assert h4_cfg.backtest.walk_forward_test_bars == 540
    assert h4_cfg.backtest.walk_forward_step_bars == 540

    bad_interval = tmp_path / "bad_interval.toml"
    bad_interval.write_text(
        raw_toml.replace('candle_interval = "HOUR_1"', 'candle_interval = "HOUR_3"'), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="exchange.candle_interval"):
        load_config(bad_interval)

    mismatch = tmp_path / "mismatch_seconds.toml"
    mismatch.write_text(
        raw_toml.replace(
            'candle_interval = "HOUR_1"',
            'candle_interval = "HOUR_1"\ncandle_interval_seconds = 14400',
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="candle_interval_seconds"):
        load_config(mismatch)
