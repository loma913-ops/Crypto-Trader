"""Unit tests for fail-fast TOML configuration loading and validation."""

from decimal import Decimal
from pathlib import Path
import pytest

from config import ConfigError, TimeframePresetConfig, load_config, with_timeframe_preset


def test_load_default_config_succeeds() -> None:
    cfg = load_config()
    assert cfg.exchange.name == "kraken"
    assert cfg.exchange.watchlist == ("BTC_USDC", "ETH_USDC", "SOL_USDC", "LINK_USDC")
    assert cfg.exchange.candle_interval == "HOUR_1"
    assert cfg.exchange.candle_interval_seconds == 3600
    assert cfg.exchange.fee_estimate_pct == Decimal("0.008")
    assert cfg.strategy.active_strategy == "custom"
    assert cfg.strategy.mtf.enabled is True
    assert cfg.strategy.mtf.regime_interval == "HOUR_4"
    assert cfg.strategy.mtf.regime_interval_seconds == 14400
    assert cfg.strategy.mtf.allow_regime_bar_entry is True
    assert cfg.firebase.region == "europe-west4"
    assert cfg.firebase.schedule_cron == "1 * * * *"
    assert cfg.firebase.max_instances == 1
    assert cfg.paper.initial_capital_usdc == Decimal("400.00")
    assert cfg.paper.taker_fee_pct == Decimal("0.008")
    assert cfg.llm.model_id == "gemini-3.8-flash"
    assert cfg.llm.thinking_level == "LOW"
    assert cfg.llm.health_max_output_tokens == 256
    assert cfg.news.min_successful_feeds == 1
    assert len(cfg.news.feeds) == 4
    assert cfg.exchange.orderbook_depth_limit == 5
    assert cfg.execution.confirm_nonce_bytes == 4
    assert cfg.execution.smart_order_retry_delay_seconds == 0.5
    assert cfg.news.rate_limit_429_cooldown_seconds == 2.0
    assert cfg.telegram.daily_heartbeat_utc_hour == 0
    assert cfg.telegram.llm_history_limit == 3
    assert cfg.telegram.llm_stats_sample_limit == 50
    assert cfg.telegram.health_cycle_max_age_multiplier == 2.0
    assert cfg.strategy.donchian_ema.ema_period == 200
    assert cfg.strategy.donchian_ema.donchian_entry_lookback == 30
    assert cfg.strategy.common.atr_stop_multiplier == Decimal("3.0")
    assert cfg.strategy.common.leader_regime_enabled is True
    assert cfg.strategy.common.leader_regime_symbol == "BTC_USDC"
    assert cfg.strategy.ichimoku.tenkan_period == 20
    assert cfg.strategy.ichimoku.kijun_period == 60
    assert cfg.strategy.ichimoku.senkou_b_period == 120
    assert cfg.strategy.ichimoku.displacement == 30
    assert cfg.risk.risk_per_trade_pct == Decimal("0.020")
    assert cfg.risk.max_open_positions == 3
    assert cfg.risk.max_total_open_risk_pct == Decimal("0.045")
    assert cfg.risk.max_drawdown_halt_pct == Decimal("0.25")
    assert cfg.backtest.initial_capital_usdc == Decimal("400.00")
    assert cfg.backtest.taker_fee_pct == Decimal("0.008")
    assert cfg.backtest.report_path == "reports/strategy_backtest_summary.md"
    assert cfg.backtest.trades_report_path == "reports/strategy_backtest_trades.md"
    assert cfg.backtest.walk_forward_train_days == 180
    assert cfg.backtest.walk_forward_test_days == 90
    assert cfg.backtest.walk_forward_step_days == 90
    assert cfg.backtest.walk_forward_train_bars == 4320
    assert cfg.backtest.walk_forward_test_bars == 2160
    assert cfg.backtest.walk_forward_step_bars == 2160
    assert cfg.backtest.no_loss_profit_factor_cap == Decimal("999.99")
    assert cfg.backtest.sensitivity_top_n == 5
    assert cfg.backtest.min_viable_canary_trades == 5
    assert cfg.strategy.custom.trend_ema_period == 250
    assert cfg.strategy.custom.st_multiplier == Decimal("4.5")
    assert cfg.strategy.custom.adx_min == Decimal("24")
    assert cfg.strategy.custom.trail_atr_multiplier == Decimal("5.5")
    assert cfg.strategy.custom.trail_step1_r == Decimal("3.5")
    assert cfg.strategy.custom.trail_step1_atr_multiplier == Decimal("3.5")
    assert cfg.strategy.custom.trail_step2_r == Decimal("6.0")
    assert cfg.strategy.custom.trail_step2_atr_multiplier == Decimal("2.5")
    assert cfg.comparison.strategies == (
        "donchian_ema",
        "ichimoku",
        "keltner_breakout",
        "supertrend_rsi",
        "dual_ema_adx",
        "custom",
        "parabolic_sar",
    )
    assert cfg.comparison.report_path == "reports/strategy_comparison.md"
    assert cfg.comparison.profit_factor_cap == Decimal("5.0")
    assert cfg.comparison.enable_timeframe_matrix is False
    assert len(cfg.comparison.timeframe_matrix) == 3
    assert cfg.backtest.sharpe_annualization_days == 365
    assert cfg.backtest.bootstrap_iterations == 1000
    assert cfg.backtest.regimes.segment_days == 180
    assert cfg.backtest.research_history.candles_dir == "data/candles_research"
    assert cfg.strategy.parabolic_sar.af_start == Decimal("0.02")
    assert cfg.optimizer.calmar_score_min == Decimal("-2.0")
    assert cfg.optimizer.calmar_score_max == Decimal("5.0")
    assert cfg.optimizer.profit_factor_score_max == Decimal("4.0")
    assert cfg.optimizer.caution_max_holdout_drawdown_pct == Decimal("25.0")
    assert cfg.optimizer.min_holdout_trades == 20
    assert cfg.optimizer.min_holdout_sharpe == Decimal("0.50")
    assert cfg.optimizer.max_bootstrap_p_value == Decimal("0.10")
    assert cfg.optimizer.walk_forward_enabled is True
    assert cfg.optimizer.walk_forward_mode == "rolling"
    assert cfg.optimizer.walk_forward_min_train_trades == 8
    assert cfg.optimizer.max_workers == 4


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
        '"LINK_USDC"', '"LINK_USDT"'
    )
    bad_file = tmp_path / "bad_pair.toml"
    bad_file.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ConfigError, match="must end with '_USDC'"):
        load_config(bad_file)


def test_invalid_active_strategy_raises_config_error(tmp_path: Path) -> None:
    bad_toml = Path("config/agent_config.toml").read_text(encoding="utf-8").replace(
        'active_strategy = "custom"', 'active_strategy = "nonexistent"'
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
        ("orderbook_depth_limit = 5", "orderbook_depth_limit = 501", "orderbook_depth_limit"),
        ('"LINK_USDC"', '"BTC_USDC"', "Duplicate entries in exchange.watchlist"),
        ('schedule_timezone = "UTC"', 'schedule_timezone = "Mars/Olympus"', "schedule_timezone"),
        ("max_retry_delay_seconds = 30.0", "max_retry_delay_seconds = 0.5", "max_retry_delay_seconds"),
        ("donchian_exit_lookback = 10", "donchian_exit_lookback = 30", "donchian_exit_lookback"),
        ("llm_stats_sample_limit = 50", "llm_stats_sample_limit = 1", "llm_stats_sample_limit"),
        ('thinking_level = "LOW"', 'thinking_level = "TURBO"', "llm.thinking_level"),
        ('thinking_level = "LOW"\n', "", "llm.thinking_level"),
        ("health_max_output_tokens = 256", "health_max_output_tokens = 4", "health_max_output_tokens"),
        ("health_max_output_tokens = 256\n", "", "llm.health_max_output_tokens"),
        ("health_cycle_max_age_multiplier = 2.0", "health_cycle_max_age_multiplier = 1.0", "health_cycle_max_age_multiplier"),
        ("health_cycle_max_age_multiplier = 2.0\n", "", "telegram.health_cycle_max_age_multiplier"),
        ("orderbook_depth_limit = 5\n", "", "exchange.orderbook_depth_limit"),
        ('name = "kraken"', 'name = "coinbase"', "exchange.name"),
        ('schedule_cron = "1 * * * *"', 'schedule_cron = "1 * * *"', "firebase.schedule_cron"),
        ("confirm_nonce_bytes = 4\n", "", "execution.confirm_nonce_bytes"),
        ("confirm_nonce_bytes = 4", "confirm_nonce_bytes = 2", "execution.confirm_nonce_bytes"),
        ("candles_per_page = 720", "candles_per_page = 100", "candles_per_page"),
        ('name = "The Block"', 'name = "CoinDesk"', "Duplicate entries in news.feeds.name"),
        ('url = "https://www.theblock.co/rss.xml"', 'url = "https://decrypt.co/feed"', "Duplicate entries in news.feeds.url"),
        ('label = "classic_relaxed_kumo"', 'label = "crypto_strict_kijun"', "Duplicate entries in comparison.ichimoku_presets.label"),
        ('label = "classic_9_26_52_26"', 'label = "crypto_20_60_120_30"', "Duplicate entries in optimizer.ichimoku.period_sets.label"),
    ]
    for idx, (old, new, pattern) in enumerate(cases):
        bad_file = tmp_path / f"bad_inv_{idx}.toml"
        bad_file.write_text(raw_toml.replace(old, new, 1), encoding="utf-8")
        with pytest.raises(ConfigError, match=pattern):
            load_config(bad_file)


def test_timeframe_switch_derives_seconds_and_walk_forward_bars(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")

    h4_file = tmp_path / "h4.toml"
    h4_toml = raw_toml.replace('candle_interval = "HOUR_1"', 'candle_interval = "HOUR_4"').replace(
        'regime_interval = "HOUR_4"', 'regime_interval = "DAY_1"'
    )
    h4_file.write_text(h4_toml, encoding="utf-8")
    h4_cfg = load_config(h4_file)
    assert h4_cfg.exchange.candle_interval == "HOUR_4"
    assert h4_cfg.exchange.candle_interval_seconds == 14400
    assert h4_cfg.strategy.mtf.regime_interval == "DAY_1"
    assert h4_cfg.strategy.mtf.regime_interval_seconds == 86400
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


def test_mtf_config_validation_rules(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")

    missing_section = tmp_path / "no_mtf.toml"
    missing_section.write_text(raw_toml.replace("[strategy.mtf]", "[strategy.mtf_off]"), encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\[mtf\]"):
        load_config(missing_section)

    missing_flag = tmp_path / "no_regime_entry_flag.toml"
    missing_flag.write_text(
        raw_toml.replace("allow_regime_bar_entry = true\n", ""), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="strategy.mtf.allow_regime_bar_entry"):
        load_config(missing_flag)

    invalid_regime = tmp_path / "bad_regime.toml"
    invalid_regime.write_text(
        raw_toml.replace('regime_interval = "HOUR_4"', 'regime_interval = "HOUR_3"'), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="strategy.mtf.regime_interval"):
        load_config(invalid_regime)

    equal_interval = tmp_path / "equal_mtf.toml"
    equal_interval.write_text(
        raw_toml.replace('regime_interval = "HOUR_4"', 'regime_interval = "HOUR_1"'), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="strictly greater"):
        load_config(equal_interval)

    smaller_interval = tmp_path / "smaller_mtf.toml"
    smaller_interval.write_text(
        raw_toml.replace('candle_interval = "HOUR_1"', 'candle_interval = "HOUR_4"').replace(
            'regime_interval = "HOUR_4"', 'regime_interval = "HOUR_1"'
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="strictly greater"):
        load_config(smaller_interval)

    # When mtf.enabled = false, regime_interval is still validated as a Kraken interval
    # but does not require > candle_interval.
    disabled = tmp_path / "disabled_mtf.toml"
    disabled.write_text(
        raw_toml.replace("enabled = true", "enabled = false").replace(
            'regime_interval = "HOUR_4"', 'regime_interval = "HOUR_1"'
        ),
        encoding="utf-8",
    )
    disabled_cfg = load_config(disabled)
    assert disabled_cfg.strategy.mtf.enabled is False


def test_leader_regime_and_portfolio_risk_config_validation(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")

    bad_leader = tmp_path / "bad_leader.toml"
    bad_leader.write_text(
        raw_toml.replace('leader_regime_symbol = "BTC_USDC"', 'leader_regime_symbol = "DOGE_USDC"'),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="leader_regime_symbol"):
        load_config(bad_leader)

    bad_risk_budget = tmp_path / "bad_risk_budget.toml"
    bad_risk_budget.write_text(
        raw_toml.replace('max_total_open_risk_pct = "0.045"', 'max_total_open_risk_pct = "0.005"'),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="max_total_open_risk_pct"):
        load_config(bad_risk_budget)

    bad_steps = tmp_path / "bad_trail_steps.toml"
    bad_steps.write_text(
        raw_toml.replace('trail_step1_r = "3.5"', 'trail_step1_r = "6.5"'),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="trail_step1_r < trail_step2_r"):
        load_config(bad_steps)


def test_new_validation_rules_and_timeframe_preset_helper(tmp_path: Path) -> None:
    raw_toml = Path("config/agent_config.toml").read_text(encoding="utf-8")

    # parabolic_sar active_strategy passes _active_strategy_warmup_bars() cleanly
    psar_active = tmp_path / "psar_active.toml"
    psar_active.write_text(
        raw_toml.replace('active_strategy = "custom"', 'active_strategy = "parabolic_sar"'),
        encoding="utf-8",
    )
    psar_cfg = load_config(psar_active)
    assert psar_cfg.strategy.active_strategy == "parabolic_sar"

    invalid_cases = [
        ('af_start = "0.02"', 'af_start = "0.30"', "af_start <= af_max"),
        ('walk_forward_mode = "rolling"', 'walk_forward_mode = "sliding"', "walk_forward_mode"),
        ("walk_forward_min_train_trades = 8", "walk_forward_min_train_trades = 99", "walk_forward_min_train_trades"),
        ('bear_return_threshold_pct = "-20.0"', 'bear_return_threshold_pct = "25.0"', "bear_return_threshold_pct"),
        ('start_date_utc = "2019-01-01"', 'start_date_utc = "2019/01/01"', "start_date_utc"),
        ('LINK_USDC = "LINKUSDC"\n', "", "symbol_map.LINK_USDC"),
        ('max_bootstrap_p_value = "0.10"', 'max_bootstrap_p_value = "0.0"', "max_bootstrap_p_value"),
        ("max_workers = 4", "max_workers = 0", "optimizer.max_workers"),
        ('intervals = ["HOUR_1", "HOUR_4", "DAY_1"]', 'intervals = ["MINUTE_10"]', "research_history.intervals"),
    ]
    for idx, (old, new, pattern) in enumerate(invalid_cases):
        bad_file = tmp_path / f"bad_new_{idx}.toml"
        bad_file.write_text(raw_toml.replace(old, new, 1), encoding="utf-8")
        with pytest.raises(ConfigError, match=pattern):
            load_config(bad_file)

    # MTF invariant on timeframe_matrix entry
    bad_matrix = tmp_path / "bad_matrix.toml"
    bad_matrix.write_text(
        raw_toml.replace('label = "DAY_1"\ncandle_interval = "DAY_1"\nmtf_enabled = false', 'label = "DAY_1"\ncandle_interval = "DAY_1"\nmtf_enabled = true'),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="strictly larger integer multiple"):
        load_config(bad_matrix)

    # with_timeframe_preset recomputes interval_seconds and walk_forward_*_bars atomically
    cfg = load_config()
    day_preset = TimeframePresetConfig(
        label="DAY_1",
        candle_interval="DAY_1",
        mtf_enabled=False,
        regime_interval="DAY_1",
        allow_regime_bar_entry=True,
    )
    day_cfg = with_timeframe_preset(cfg, day_preset)
    assert day_cfg.exchange.candle_interval == "DAY_1"
    assert day_cfg.exchange.candle_interval_seconds == 86400
    assert day_cfg.strategy.mtf.enabled is False
    assert day_cfg.backtest.walk_forward_train_bars == 180
    assert day_cfg.backtest.walk_forward_test_bars == 90
    assert day_cfg.backtest.walk_forward_step_bars == 90

    week_preset = TimeframePresetConfig(
        label="WEEK_1",
        candle_interval="WEEK_1",
        mtf_enabled=False,
        regime_interval="WEEK_1",
        allow_regime_bar_entry=True,
    )
    with pytest.raises(ConfigError, match="require at least 50 bars"):
        with_timeframe_preset(cfg, week_preset)
