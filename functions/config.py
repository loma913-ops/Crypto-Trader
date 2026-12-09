"""Strict TOML configuration loader and validator with zero hardcoded fallbacks."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
import math
import os
from pathlib import Path
import tomllib
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


VALID_ICHIMOKU_EXIT_MODES = frozenset({"kijun_cross", "kumo_break", "tk_cross"})
VALID_WALK_FORWARD_MODES = frozenset({"rolling", "anchored"})
REGISTERED_STRATEGIES: tuple[str, ...] = (
    "donchian_ema",
    "ichimoku",
    "keltner_breakout",
    "supertrend_rsi",
    "dual_ema_adx",
    "custom",
    "parabolic_sar",
)
VALID_STRATEGIES = frozenset(REGISTERED_STRATEGIES)
VALID_EXCHANGES = frozenset({"poloniex"})
VALID_FIREBASE_MEMORY_MB = frozenset({128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768})
VALID_POLONIEX_ORDERBOOK_LIMITS = frozenset({5, 10, 20, 50, 100, 150})
VALID_LLM_THINKING_LEVELS = frozenset({"NONE", "MINIMAL", "LOW", "MEDIUM", "HIGH"})
POLONIEX_CANDLE_INTERVAL_SECONDS: dict[str, int] = {
    "MINUTE_1": 60,
    "MINUTE_5": 300,
    "MINUTE_10": 600,
    "MINUTE_15": 900,
    "MINUTE_30": 1800,
    "HOUR_1": 3600,
    "HOUR_2": 7200,
    "HOUR_4": 14400,
    "HOUR_6": 21600,
    "HOUR_12": 43200,
    "DAY_1": 86400,
    "DAY_3": 259200,
    "WEEK_1": 604800,
}
VALID_RESEARCH_INTERVALS = frozenset(
    k for k in POLONIEX_CANDLE_INTERVAL_SECONDS if k != "MINUTE_10"
)


class ConfigError(ValueError):
    """Raised when configuration is missing, malformed, or fails validation."""


@dataclass(frozen=True)
class ExchangeConfig:
    """Exchange connectivity and market universe configuration."""

    name: str
    base_url: str
    quote_currency: str
    watchlist: tuple[str, ...]
    candle_interval: str
    candle_interval_seconds: int
    request_timeout_seconds: int
    max_retries: int
    retry_backoff_seconds: float
    max_retry_delay_seconds: float
    rate_limit_requests_per_second: float
    rate_limit_burst: int
    candles_per_page: int
    recv_window_ms: int
    private_rate_limit_requests_per_second: float
    private_rate_limit_burst: int
    fee_estimate_pct: Decimal
    wallet_sync_lookback_seconds: int
    orderbook_depth_limit: int


@dataclass(frozen=True)
class StrategyCommonConfig:
    """Shared ATR stop, ratchet, leader regime, and cooldown parameters across strategies."""

    atr_period: int
    atr_stop_multiplier: Decimal
    stop_ratchet_min_pct: Decimal
    stop_ratchet_min_ticks: int
    reentry_cooldown_bars: int
    leader_regime_enabled: bool
    leader_regime_symbol: str


@dataclass(frozen=True)
class StrategyMtfConfig:
    """Multi-timeframe (higher-TF regime + lower-TF entry) configuration."""

    enabled: bool
    regime_interval: str
    regime_interval_seconds: int
    allow_regime_bar_entry: bool


@dataclass(frozen=True)
class DonchianEmaConfig:
    """Parameters for the Donchian channel breakout + EMA trend strategy."""

    ema_period: int
    donchian_entry_lookback: int
    donchian_exit_lookback: int


@dataclass(frozen=True)
class IchimokuConfig:
    """Parameters for the Ichimoku Kinko Hyo long-only spot strategy."""

    tenkan_period: int
    kijun_period: int
    senkou_b_period: int
    displacement: int
    require_bullish_future_kumo: bool
    require_chikou_above_price: bool
    exit_mode: str


@dataclass(frozen=True)
class IchimokuPresetConfig:
    """Named Ichimoku preset evaluated during strategy comparison."""

    label: str
    params: IchimokuConfig


@dataclass(frozen=True)
class KeltnerBreakoutConfig:
    """Parameters for the Keltner Channel ATR breakout + macro EMA strategy."""

    trend_ema_period: int
    channel_ema_period: int
    channel_atr_period: int
    upper_atr_multiplier: Decimal
    exit_atr_multiplier: Decimal


@dataclass(frozen=True)
class SupertrendRsiConfig:
    """Parameters for the Supertrend + RSI momentum + macro EMA strategy."""

    trend_ema_period: int
    st_atr_period: int
    st_multiplier: Decimal
    rsi_period: int
    rsi_min: Decimal
    rsi_max: Decimal
    require_fresh_flip: bool


@dataclass(frozen=True)
class DualEmaAdxConfig:
    """Parameters for the Dual EMA crossover + ADX trend-strength strategy."""

    trend_ema_period: int
    fast_ema_period: int
    slow_ema_period: int
    adx_period: int
    adx_threshold: Decimal
    require_fresh_signal: bool


@dataclass(frozen=True)
class CustomStrategyConfig:
    """Parameters for the custom ADX/DI regime-filtered Supertrend + wide ATR trail strategy."""

    trend_ema_period: int
    st_atr_period: int
    st_multiplier: Decimal
    rsi_period: int
    rsi_min: Decimal
    rsi_max: Decimal
    adx_period: int
    adx_min: Decimal
    require_di_bullish: bool
    require_fresh_flip: bool
    trail_atr_multiplier: Decimal
    trail_step1_r: Decimal
    trail_step1_atr_multiplier: Decimal
    trail_step2_r: Decimal
    trail_step2_atr_multiplier: Decimal


@dataclass(frozen=True)
class ParabolicSarConfig:
    """Parameters for the low-DOF Parabolic SAR + macro EMA trend strategy."""

    trend_ema_period: int
    af_start: Decimal
    af_step: Decimal
    af_max: Decimal
    require_fresh_flip: bool
    use_sar_as_trailing_stop: bool


@dataclass(frozen=True)
class StrategyConfig:
    """Top-level pluggable strategy configuration."""

    active_strategy: str
    common: StrategyCommonConfig
    mtf: StrategyMtfConfig
    donchian_ema: DonchianEmaConfig
    ichimoku: IchimokuConfig
    keltner_breakout: KeltnerBreakoutConfig
    supertrend_rsi: SupertrendRsiConfig
    dual_ema_adx: DualEmaAdxConfig
    custom: CustomStrategyConfig
    parabolic_sar: ParabolicSarConfig


@dataclass(frozen=True)
class RiskConfig:
    """Position sizing, exposure caps, and circuit breaker thresholds."""

    risk_per_trade_pct: Decimal
    max_asset_notional_pct: Decimal
    min_quote_reserve_pct: Decimal
    min_notional_buffer_multiplier: Decimal
    max_open_positions: int
    max_total_open_risk_pct: Decimal
    daily_loss_halt_pct: Decimal
    max_drawdown_halt_pct: Decimal
    max_consecutive_errors: int


@dataclass(frozen=True)
class ExecutionConfig:
    """Order execution, retry, and lease timing parameters."""

    ioc_slippage_cap_pct: Decimal
    smart_order_retries: int
    lock_ttl_seconds: int
    confirm_nonce_ttl_seconds: int
    confirm_nonce_bytes: int
    smart_order_retry_delay_seconds: float


@dataclass(frozen=True)
class RegimeDiagnosticConfig:
    """Thresholds and segment window for market-regime backtest diagnostics."""

    bull_return_threshold_pct: Decimal
    bear_return_threshold_pct: Decimal
    segment_days: int


@dataclass(frozen=True)
class ResearchHistoryConfig:
    """Optional research-only multi-cycle historical OHLCV importer settings."""

    enabled: bool
    base_url: str
    candles_dir: str
    start_date_utc: str
    intervals: tuple[str, ...]
    candles_per_page: int
    request_timeout_seconds: int
    max_retries: int
    retry_backoff_seconds: float
    max_retry_delay_seconds: float
    rate_limit_requests_per_second: float
    rate_limit_burst: int
    symbol_map: dict[str, str]


@dataclass(frozen=True)
class BacktestConfig:
    """Local historical backtest, walk-forward, and feasibility settings."""

    initial_capital_usdt: Decimal
    taker_fee_pct: Decimal
    slippage_pct: Decimal
    history_days: int
    candles_dir: str
    report_path: str
    trades_report_path: str
    walk_forward_train_days: int
    walk_forward_test_days: int
    walk_forward_step_days: int
    walk_forward_train_bars: int
    walk_forward_test_bars: int
    walk_forward_step_bars: int
    sensitivity_entry_lookbacks: tuple[int, ...]
    sensitivity_exit_lookbacks: tuple[int, ...]
    sensitivity_atr_multipliers: tuple[Decimal, ...]
    sensitivity_cooldown_bars: tuple[int, ...]
    canary_test_capitals_usdt: tuple[Decimal, ...]
    no_loss_profit_factor_cap: Decimal
    sensitivity_top_n: int
    min_viable_canary_trades: int
    sharpe_annualization_days: int
    sharpe_risk_free_rate_annual: Decimal
    bootstrap_iterations: int
    bootstrap_seed: int
    regimes: RegimeDiagnosticConfig
    research_history: ResearchHistoryConfig


@dataclass(frozen=True)
class TimeframePresetConfig:
    """Single timeframe configuration preset evaluated in cross-timeframe matrix."""

    label: str
    candle_interval: str
    mtf_enabled: bool
    regime_interval: str
    allow_regime_bar_entry: bool


@dataclass(frozen=True)
class ComparisonConfig:
    """Side-by-side strategy comparison and decision scorecard weights."""

    strategies: tuple[str, ...]
    report_path: str
    stress_slippage_levels: tuple[Decimal, ...]
    weight_total_return: Decimal
    weight_calmar: Decimal
    weight_profit_factor: Decimal
    weight_oos_avg_return: Decimal
    weight_oos_positive_ratio: Decimal
    profit_factor_cap: Decimal
    ichimoku_presets: tuple[IchimokuPresetConfig, ...]
    enable_timeframe_matrix: bool
    timeframe_matrix: tuple[TimeframePresetConfig, ...]


@dataclass(frozen=True)
class DonchianGridConfig:
    """Coarse parameter grid for Donchian+EMA plateau exploration."""

    ema_periods: tuple[int, ...]
    entry_lookbacks: tuple[int, ...]
    exit_lookbacks: tuple[int, ...]


@dataclass(frozen=True)
class KeltnerGridConfig:
    """Coarse parameter grid for Keltner Breakout plateau exploration."""

    trend_ema_periods: tuple[int, ...]
    channel_ema_periods: tuple[int, ...]
    upper_atr_multipliers: tuple[Decimal, ...]
    exit_atr_multipliers: tuple[Decimal, ...]


@dataclass(frozen=True)
class SupertrendRsiGridConfig:
    """Coarse parameter grid for Supertrend+RSI plateau exploration."""

    trend_ema_periods: tuple[int, ...]
    st_atr_periods: tuple[int, ...]
    st_multipliers: tuple[Decimal, ...]
    rsi_mins: tuple[Decimal, ...]
    rsi_maxs: tuple[Decimal, ...]


@dataclass(frozen=True)
class DualEmaAdxGridConfig:
    """Coarse parameter grid for Dual EMA+ADX plateau exploration."""

    trend_ema_periods: tuple[int, ...]
    fast_ema_periods: tuple[int, ...]
    slow_ema_periods: tuple[int, ...]
    adx_thresholds: tuple[Decimal, ...]


@dataclass(frozen=True)
class IchimokuPeriodSet:
    """Named Ichimoku period tuple tested during plateau exploration."""

    label: str
    tenkan_period: int
    kijun_period: int
    senkou_b_period: int
    displacement: int


@dataclass(frozen=True)
class IchimokuGridConfig:
    """Coarse parameter grid for Ichimoku plateau exploration."""

    period_sets: tuple[IchimokuPeriodSet, ...]
    require_bullish_future_kumo: tuple[bool, ...]
    require_chikou_above_price: tuple[bool, ...]
    exit_modes: tuple[str, ...]


@dataclass(frozen=True)
class CustomGridConfig:
    """Coarse parameter grid for Custom strategy plateau exploration."""

    trend_ema_periods: tuple[int, ...]
    st_multipliers: tuple[Decimal, ...]
    adx_mins: tuple[Decimal, ...]
    trail_atr_multipliers: tuple[Decimal, ...]


@dataclass(frozen=True)
class ParabolicSarGridConfig:
    """Coarse parameter grid for Parabolic SAR plateau exploration."""

    trend_ema_periods: tuple[int, ...]
    af_starts: tuple[Decimal, ...]
    af_steps: tuple[Decimal, ...]
    af_maxs: tuple[Decimal, ...]


@dataclass(frozen=True)
class OptimizerConfig:
    """Anti-overfitting Train/Holdout plateau explorer settings and coarse grids."""

    strategies: tuple[str, ...]
    report_path: str
    train_ratio: Decimal
    min_train_trades: int
    max_train_drawdown_pct: Decimal
    min_neighbor_profitable_ratio: Decimal
    top_candidates_to_show: int
    calmar_score_min: Decimal
    calmar_score_max: Decimal
    profit_factor_score_max: Decimal
    caution_max_holdout_drawdown_pct: Decimal
    min_holdout_trades: int
    min_holdout_sharpe: Decimal
    max_bootstrap_p_value: Decimal
    walk_forward_enabled: bool
    walk_forward_mode: str
    walk_forward_min_train_trades: int
    walk_forward_min_folds: int
    walk_forward_min_positive_fold_ratio: Decimal
    max_workers: int
    donchian_ema: DonchianGridConfig
    keltner_breakout: KeltnerGridConfig
    supertrend_rsi: SupertrendRsiGridConfig
    dual_ema_adx: DualEmaAdxGridConfig
    ichimoku: IchimokuGridConfig
    custom: CustomGridConfig
    parabolic_sar: ParabolicSarGridConfig


@dataclass(frozen=True)
class FirebaseConfig:
    """Firebase Cloud Functions 2nd gen runtime, schedule, and secret names."""

    region: str
    schedule_cron: str
    schedule_timezone: str
    max_instances: int
    cycle_timeout_seconds: int
    webhook_timeout_seconds: int
    memory_mb: int
    exchange_secret_name: str
    ops_secret_name: str


@dataclass(frozen=True)
class PaperConfig:
    """Shadow-mode PaperAdapter simulation capital and execution assumptions."""

    initial_capital_usdt: Decimal
    taker_fee_pct: Decimal
    slippage_pct: Decimal


@dataclass(frozen=True)
class LlmConfig:
    """Gemini Developer API veto gate model, rate limit, and bounds."""

    model_id: str
    temperature: float
    thinking_level: str
    timeout_seconds: int
    max_output_tokens: int
    health_max_output_tokens: int
    rate_limit_requests_per_second: float
    rate_limit_burst: int
    max_retries: int
    retry_backoff_seconds: float
    max_retry_delay_seconds: float
    max_rationale_chars: int
    allowed_risk_flags: tuple[str, ...]


@dataclass(frozen=True)
class NewsFeedConfig:
    """Single curated RSS/Atom news feed definition."""

    name: str
    url: str


@dataclass(frozen=True)
class NewsConfig:
    """Keyless RSS news aggregation and local keyword filtering rules."""

    lookback_hours: int
    request_timeout_seconds: int
    max_headlines_total: int
    max_headline_chars: int
    min_successful_feeds: int
    rate_limit_requests_per_second: float
    rate_limit_burst: int
    rate_limit_429_cooldown_seconds: float
    global_keywords: tuple[str, ...]
    asset_keywords: dict[str, tuple[str, ...]]
    feeds: tuple[NewsFeedConfig, ...]


@dataclass(frozen=True)
class TelegramConfig:
    """Telegram Bot API outbound client and webhook security limits."""

    api_base_url: str
    request_timeout_seconds: int
    max_retries: int
    retry_backoff_seconds: float
    max_retry_delay_seconds: float
    rate_limit_requests_per_second: float
    rate_limit_burst: int
    max_message_chars: int
    max_webhook_payload_bytes: int
    daily_heartbeat_utc_hour: int
    llm_history_limit: int
    llm_stats_sample_limit: int
    health_cycle_max_age_multiplier: float


@dataclass(frozen=True)
class AgentConfig:
    """Top-level validated configuration container."""

    exchange: ExchangeConfig
    strategy: StrategyConfig
    risk: RiskConfig
    execution: ExecutionConfig
    firebase: FirebaseConfig
    paper: PaperConfig
    llm: LlmConfig
    news: NewsConfig
    telegram: TelegramConfig
    backtest: BacktestConfig
    comparison: ComparisonConfig
    optimizer: OptimizerConfig


def _require_section(raw: dict[str, Any], section: str) -> dict[str, Any]:
    if section not in raw or not isinstance(raw[section], dict):
        raise ConfigError(f"Missing or invalid config section: [{section}]")
    return raw[section]


def _require_key(table: dict[str, Any], section: str, key: str) -> Any:
    if key not in table:
        raise ConfigError(f"Missing required config key: {section}.{key}")
    return table[key]


def _req_str(table: dict[str, Any], section: str, key: str) -> str:
    val = _require_key(table, section, key)
    if not isinstance(val, str) or not val.strip():
        raise ConfigError(f"Config key {section}.{key} must be a non-empty string")
    return val.strip()


def _req_bool(table: dict[str, Any], section: str, key: str) -> bool:
    val = _require_key(table, section, key)
    if not isinstance(val, bool):
        raise ConfigError(f"Config key {section}.{key} must be a boolean")
    return val


def _req_int(
    table: dict[str, Any],
    section: str,
    key: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    val = _require_key(table, section, key)
    if isinstance(val, bool) or not isinstance(val, int):
        raise ConfigError(f"Config key {section}.{key} must be an integer")
    if min_val is not None and val < min_val:
        raise ConfigError(f"Config key {section}.{key} must be >= {min_val}, got {val}")
    if max_val is not None and val > max_val:
        raise ConfigError(f"Config key {section}.{key} must be <= {max_val}, got {val}")
    return val


def _req_url(table: dict[str, Any], section: str, key: str) -> str:
    val = _req_str(table, section, key)
    if not (val.startswith("https://") or val.startswith("http://")):
        raise ConfigError(f"Config key {section}.{key} must be an http(s) URL, got {val!r}")
    return val


def _req_float(
    table: dict[str, Any],
    section: str,
    key: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    val = _require_key(table, section, key)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ConfigError(f"Config key {section}.{key} must be a number")
    result = float(val)
    if not math.isfinite(result):
        raise ConfigError(f"Config key {section}.{key} must be finite, got {result}")
    if min_val is not None and result < min_val:
        raise ConfigError(f"Config key {section}.{key} must be >= {min_val}, got {result}")
    if max_val is not None and result > max_val:
        raise ConfigError(f"Config key {section}.{key} must be <= {max_val}, got {result}")
    return result


def _parse_decimal(raw_val: Any, label: str) -> Decimal:
    if isinstance(raw_val, bool) or not isinstance(raw_val, (str, int, float)):
        raise ConfigError(f"Config key {label} must be a string or number representing Decimal")
    try:
        dec = Decimal(str(raw_val))
    except InvalidOperation as exc:
        raise ConfigError(f"Config key {label} is not a valid Decimal: {raw_val!r}") from exc
    if not dec.is_finite():
        raise ConfigError(f"Config key {label} must be finite, got {raw_val!r}")
    return dec


def _req_decimal(
    table: dict[str, Any],
    section: str,
    key: str,
    *,
    gt: Decimal | None = None,
    ge: Decimal | None = None,
    lt: Decimal | None = None,
    le: Decimal | None = None,
) -> Decimal:
    dec = _parse_decimal(_require_key(table, section, key), f"{section}.{key}")
    if gt is not None and not (dec > gt):
        raise ConfigError(f"Config key {section}.{key} must be > {gt}, got {dec}")
    if ge is not None and not (dec >= ge):
        raise ConfigError(f"Config key {section}.{key} must be >= {ge}, got {dec}")
    if lt is not None and not (dec < lt):
        raise ConfigError(f"Config key {section}.{key} must be < {lt}, got {dec}")
    if le is not None and not (dec <= le):
        raise ConfigError(f"Config key {section}.{key} must be <= {le}, got {dec}")
    return dec


def _req_str_list(table: dict[str, Any], section: str, key: str) -> tuple[str, ...]:
    val = _require_key(table, section, key)
    if not isinstance(val, list) or not val:
        raise ConfigError(f"Config key {section}.{key} must be a non-empty list of strings")
    items: list[str] = []
    for item in val:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"Config key {section}.{key} must contain only non-empty strings")
        items.append(item.strip())
    return tuple(items)


def _req_int_list(table: dict[str, Any], section: str, key: str, *, min_val: int = 0) -> tuple[int, ...]:
    val = _require_key(table, section, key)
    if not isinstance(val, list) or not val:
        raise ConfigError(f"Config key {section}.{key} must be a non-empty list of integers")
    items: list[int] = []
    for item in val:
        if isinstance(item, bool) or not isinstance(item, int) or item < min_val:
            raise ConfigError(f"Config key {section}.{key} elements must be integers >= {min_val}")
        items.append(item)
    return tuple(items)


def _req_decimal_list(
    table: dict[str, Any],
    section: str,
    key: str,
    *,
    gt: Decimal | None = Decimal("0"),
    ge: Decimal | None = None,
    lt: Decimal | None = None,
    le: Decimal | None = None,
) -> tuple[Decimal, ...]:
    val = _require_key(table, section, key)
    if not isinstance(val, list) or not val:
        raise ConfigError(f"Config key {section}.{key} must be a non-empty list of Decimals")
    items: list[Decimal] = []
    for idx, item in enumerate(val):
        dec = _parse_decimal(item, f"{section}.{key}[{idx}]")
        if gt is not None and not (dec > gt):
            raise ConfigError(f"Config key {section}.{key}[{idx}] must be > {gt}, got {dec}")
        if ge is not None and not (dec >= ge):
            raise ConfigError(f"Config key {section}.{key}[{idx}] must be >= {ge}, got {dec}")
        if lt is not None and not (dec < lt):
            raise ConfigError(f"Config key {section}.{key}[{idx}] must be < {lt}, got {dec}")
        if le is not None and not (dec <= le):
            raise ConfigError(f"Config key {section}.{key}[{idx}] must be <= {le}, got {dec}")
        items.append(dec)
    return tuple(items)


def _check_unique(items: tuple[str, ...], label: str) -> None:
    if len(set(items)) != len(items):
        seen: set[str] = set()
        dups: list[str] = []
        for item in items:
            if item in seen and item not in dups:
                dups.append(item)
            seen.add(item)
        raise ConfigError(f"Duplicate entries in {label}: {dups}")


def _req_bool_list(table: dict[str, Any], section: str, key: str) -> tuple[bool, ...]:
    val = _require_key(table, section, key)
    if not isinstance(val, list) or not val:
        raise ConfigError(f"Config key {section}.{key} must be a non-empty list of booleans")
    items: list[bool] = []
    for item in val:
        if not isinstance(item, bool):
            raise ConfigError(f"Config key {section}.{key} must contain only booleans")
        items.append(item)
    return tuple(items)


def _parse_ichimoku_periods(table: dict[str, Any], section: str) -> tuple[int, int, int, int]:
    tenkan = _req_int(table, section, "tenkan_period", min_val=2)
    kijun = _req_int(table, section, "kijun_period", min_val=2)
    senkou_b = _req_int(table, section, "senkou_b_period", min_val=2)
    displacement = _req_int(table, section, "displacement", min_val=1)
    if not (tenkan < kijun <= senkou_b):
        raise ConfigError(
            f"{section}: require tenkan_period < kijun_period <= senkou_b_period, "
            f"got {tenkan}/{kijun}/{senkou_b}"
        )
    return tenkan, kijun, senkou_b, displacement


def _parse_ichimoku_config(table: dict[str, Any], section: str) -> IchimokuConfig:
    tenkan, kijun, senkou_b, displacement = _parse_ichimoku_periods(table, section)
    exit_mode = _req_str(table, section, "exit_mode")
    if exit_mode not in VALID_ICHIMOKU_EXIT_MODES:
        raise ConfigError(
            f"{section}.exit_mode must be one of {sorted(VALID_ICHIMOKU_EXIT_MODES)}, got {exit_mode!r}"
        )
    return IchimokuConfig(
        tenkan_period=tenkan,
        kijun_period=kijun,
        senkou_b_period=senkou_b,
        displacement=displacement,
        require_bullish_future_kumo=_req_bool(table, section, "require_bullish_future_kumo"),
        require_chikou_above_price=_req_bool(table, section, "require_chikou_above_price"),
        exit_mode=exit_mode,
    )


def _active_strategy_warmup_bars(strategy: StrategyConfig) -> int:
    name = strategy.active_strategy
    atr_warmup = strategy.common.atr_period + 1
    if name == "donchian_ema":
        p = strategy.donchian_ema
        return max(p.ema_period, p.donchian_entry_lookback, atr_warmup)
    if name == "ichimoku":
        p_ich = strategy.ichimoku
        return max(p_ich.senkou_b_period + p_ich.displacement, atr_warmup)
    if name == "keltner_breakout":
        p_kel = strategy.keltner_breakout
        return max(
            p_kel.trend_ema_period,
            p_kel.channel_ema_period,
            p_kel.channel_atr_period + 1,
            atr_warmup,
        )
    if name == "supertrend_rsi":
        p_st = strategy.supertrend_rsi
        return max(
            p_st.trend_ema_period,
            p_st.st_atr_period + 2,
            p_st.rsi_period + 1,
            atr_warmup,
        )
    if name == "dual_ema_adx":
        p_de = strategy.dual_ema_adx
        return max(
            p_de.trend_ema_period,
            p_de.slow_ema_period,
            (2 * p_de.adx_period) + 1,
            atr_warmup,
        )
    if name == "custom":
        p_cu = strategy.custom
        return max(
            p_cu.trend_ema_period,
            p_cu.st_atr_period + 2,
            p_cu.rsi_period + 1,
            (2 * p_cu.adx_period) + 1,
            atr_warmup,
        )
    if name == "parabolic_sar":
        p_sar = strategy.parabolic_sar
        return max(p_sar.trend_ema_period, 3, atr_warmup)
    raise ConfigError(f"Unsupported active_strategy: {name!r}")


def _compute_walk_forward_bars(
    *,
    train_days: int,
    test_days: int,
    step_days: int,
    candle_interval: str,
    candle_interval_seconds: int,
) -> tuple[int, int, int]:
    """Derive and strictly validate walk-forward bar counts from day windows and bar interval."""
    wf_train_bars = (train_days * 86_400) // candle_interval_seconds
    wf_test_bars = (test_days * 86_400) // candle_interval_seconds
    wf_step_bars = (step_days * 86_400) // candle_interval_seconds
    if wf_train_bars < 50:
        raise ConfigError(
            f"backtest.walk_forward_train_days ({train_days}) yields {wf_train_bars} bars at "
            f"{candle_interval}; require at least 50 bars"
        )
    if wf_test_bars < 20:
        raise ConfigError(
            f"backtest.walk_forward_test_days ({test_days}) yields {wf_test_bars} bars at "
            f"{candle_interval}; require at least 20 bars"
        )
    if wf_step_bars < 10:
        raise ConfigError(
            f"backtest.walk_forward_step_days ({step_days}) yields {wf_step_bars} bars at "
            f"{candle_interval}; require at least 10 bars"
        )
    return wf_train_bars, wf_test_bars, wf_step_bars


def default_config_path() -> Path:
    """Resolve the config file path from env var, local repo config dir, or Cloud Run bundle."""
    env_path = os.environ.get("CRYPTO_AGENT_CONFIG_PATH")
    if env_path:
        return Path(env_path)
    repo_path = Path(__file__).resolve().parent.parent / "config" / "agent_config.toml"
    if repo_path.is_file():
        return repo_path
    return Path(__file__).resolve().parent / "agent_config.toml"


def load_config(config_path: str | Path | None = None) -> AgentConfig:
    """Load and strictly validate agent configuration from TOML."""
    path = Path(config_path) if config_path is not None else default_config_path()
    if not path.is_file():
        raise ConfigError(f"Configuration file not found: {path}")

    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML syntax in {path}: {exc}") from exc

    ex_tbl = _require_section(raw, "exchange")
    st_tbl = _require_section(raw, "strategy")
    st_common_tbl = _require_section(st_tbl, "common")
    st_mtf_tbl = _require_section(st_tbl, "mtf")
    st_donchian_tbl = _require_section(st_tbl, "donchian_ema")
    st_ichimoku_tbl = _require_section(st_tbl, "ichimoku")
    st_keltner_tbl = _require_section(st_tbl, "keltner_breakout")
    st_supertrend_tbl = _require_section(st_tbl, "supertrend_rsi")
    st_dual_ema_tbl = _require_section(st_tbl, "dual_ema_adx")
    st_custom_tbl = _require_section(st_tbl, "custom")
    st_psar_tbl = _require_section(st_tbl, "parabolic_sar")
    rk_tbl = _require_section(raw, "risk")
    exec_tbl = _require_section(raw, "execution")
    fb_tbl = _require_section(raw, "firebase")
    paper_tbl = _require_section(raw, "paper")
    llm_tbl = _require_section(raw, "llm")
    news_tbl = _require_section(raw, "news")
    tg_tbl = _require_section(raw, "telegram")
    bt_tbl = _require_section(raw, "backtest")
    cmp_tbl = _require_section(raw, "comparison")
    opt_tbl = _require_section(raw, "optimizer")

    quote_currency = _req_str(ex_tbl, "exchange", "quote_currency")
    watchlist = _req_str_list(ex_tbl, "exchange", "watchlist")
    _check_unique(watchlist, "exchange.watchlist")
    expected_suffix = f"_{quote_currency}"
    for symbol in watchlist:
        if not symbol.endswith(expected_suffix):
            raise ConfigError(
                f"Watchlist symbol {symbol!r} must end with {expected_suffix!r}"
            )

    ex_retry_backoff = _req_float(ex_tbl, "exchange", "retry_backoff_seconds", min_val=0.0)
    ex_max_retry_delay = _req_float(ex_tbl, "exchange", "max_retry_delay_seconds", min_val=0.0)
    if ex_max_retry_delay < ex_retry_backoff:
        raise ConfigError(
            f"exchange.max_retry_delay_seconds ({ex_max_retry_delay}) must be >= "
            f"exchange.retry_backoff_seconds ({ex_retry_backoff})"
        )
    orderbook_depth_limit = _req_int(ex_tbl, "exchange", "orderbook_depth_limit", min_val=5, max_val=150)
    if orderbook_depth_limit not in VALID_POLONIEX_ORDERBOOK_LIMITS:
        raise ConfigError(
            f"exchange.orderbook_depth_limit must be one of {sorted(VALID_POLONIEX_ORDERBOOK_LIMITS)}, "
            f"got {orderbook_depth_limit}"
        )

    candle_interval = _req_str(ex_tbl, "exchange", "candle_interval")
    if candle_interval not in POLONIEX_CANDLE_INTERVAL_SECONDS:
        raise ConfigError(
            f"exchange.candle_interval must be one of {sorted(POLONIEX_CANDLE_INTERVAL_SECONDS)}, "
            f"got {candle_interval!r}"
        )
    candle_interval_seconds = POLONIEX_CANDLE_INTERVAL_SECONDS[candle_interval]
    if "candle_interval_seconds" in ex_tbl:
        explicit_interval_seconds = _req_int(ex_tbl, "exchange", "candle_interval_seconds", min_val=60)
        if explicit_interval_seconds != candle_interval_seconds:
            raise ConfigError(
                f"exchange.candle_interval_seconds ({explicit_interval_seconds}) does not match "
                f"exchange.candle_interval {candle_interval!r} ({candle_interval_seconds}s)"
            )

    exchange_name = _req_str(ex_tbl, "exchange", "name").lower()
    if exchange_name not in VALID_EXCHANGES:
        raise ConfigError(
            f"exchange.name must be one of {sorted(VALID_EXCHANGES)}, got {exchange_name!r}"
        )

    exchange = ExchangeConfig(
        name=exchange_name,
        base_url=_req_url(ex_tbl, "exchange", "base_url").rstrip("/"),
        quote_currency=quote_currency,
        watchlist=watchlist,
        candle_interval=candle_interval,
        candle_interval_seconds=candle_interval_seconds,
        request_timeout_seconds=_req_int(ex_tbl, "exchange", "request_timeout_seconds", min_val=1),
        max_retries=_req_int(ex_tbl, "exchange", "max_retries", min_val=0),
        retry_backoff_seconds=ex_retry_backoff,
        max_retry_delay_seconds=ex_max_retry_delay,
        rate_limit_requests_per_second=_req_float(
            ex_tbl, "exchange", "rate_limit_requests_per_second", min_val=0.001
        ),
        rate_limit_burst=_req_int(ex_tbl, "exchange", "rate_limit_burst", min_val=1),
        candles_per_page=_req_int(ex_tbl, "exchange", "candles_per_page", min_val=1, max_val=500),
        recv_window_ms=_req_int(ex_tbl, "exchange", "recv_window_ms", min_val=100, max_val=60000),
        private_rate_limit_requests_per_second=_req_float(
            ex_tbl, "exchange", "private_rate_limit_requests_per_second", min_val=0.001
        ),
        private_rate_limit_burst=_req_int(ex_tbl, "exchange", "private_rate_limit_burst", min_val=1),
        fee_estimate_pct=_req_decimal(
            ex_tbl, "exchange", "fee_estimate_pct", ge=Decimal("0"), lt=Decimal("0.1")
        ),
        wallet_sync_lookback_seconds=_req_int(
            ex_tbl, "exchange", "wallet_sync_lookback_seconds", min_val=0, max_val=86400
        ),
        orderbook_depth_limit=orderbook_depth_limit,
    )

    active_strategy = _req_str(st_tbl, "strategy", "active_strategy")
    if active_strategy not in VALID_STRATEGIES:
        raise ConfigError(
            f"strategy.active_strategy must be one of {sorted(VALID_STRATEGIES)}, got {active_strategy!r}"
        )

    leader_regime_enabled = _req_bool(st_common_tbl, "strategy.common", "leader_regime_enabled")
    leader_regime_symbol = _req_str(st_common_tbl, "strategy.common", "leader_regime_symbol")
    if leader_regime_enabled and leader_regime_symbol not in watchlist:
        raise ConfigError(
            f"strategy.common.leader_regime_symbol {leader_regime_symbol!r} must be in exchange.watchlist {list(watchlist)}"
        )

    common = StrategyCommonConfig(
        atr_period=_req_int(st_common_tbl, "strategy.common", "atr_period", min_val=2),
        atr_stop_multiplier=_req_decimal(st_common_tbl, "strategy.common", "atr_stop_multiplier", gt=Decimal("0")),
        stop_ratchet_min_pct=_req_decimal(
            st_common_tbl, "strategy.common", "stop_ratchet_min_pct", ge=Decimal("0"), lt=Decimal("1")
        ),
        stop_ratchet_min_ticks=_req_int(st_common_tbl, "strategy.common", "stop_ratchet_min_ticks", min_val=1),
        reentry_cooldown_bars=_req_int(st_common_tbl, "strategy.common", "reentry_cooldown_bars", min_val=0),
        leader_regime_enabled=leader_regime_enabled,
        leader_regime_symbol=leader_regime_symbol,
    )

    mtf_enabled = _req_bool(st_mtf_tbl, "strategy.mtf", "enabled")
    regime_interval = _req_str(st_mtf_tbl, "strategy.mtf", "regime_interval")
    allow_regime_bar_entry = _req_bool(st_mtf_tbl, "strategy.mtf", "allow_regime_bar_entry")
    if regime_interval not in POLONIEX_CANDLE_INTERVAL_SECONDS:
        raise ConfigError(
            f"strategy.mtf.regime_interval must be one of {sorted(POLONIEX_CANDLE_INTERVAL_SECONDS)}, "
            f"got {regime_interval!r}"
        )
    regime_interval_seconds = POLONIEX_CANDLE_INTERVAL_SECONDS[regime_interval]
    if mtf_enabled:
        if regime_interval_seconds <= candle_interval_seconds:
            raise ConfigError(
                f"strategy.mtf.regime_interval ({regime_interval}, {regime_interval_seconds}s) "
                f"must be strictly greater than exchange.candle_interval "
                f"({candle_interval}, {candle_interval_seconds}s)"
            )
        if regime_interval_seconds % candle_interval_seconds != 0:
            raise ConfigError(
                f"strategy.mtf.regime_interval ({regime_interval}, {regime_interval_seconds}s) "
                f"must be an integer multiple of exchange.candle_interval "
                f"({candle_interval}, {candle_interval_seconds}s)"
            )
    mtf_cfg = StrategyMtfConfig(
        enabled=mtf_enabled,
        regime_interval=regime_interval,
        regime_interval_seconds=regime_interval_seconds,
        allow_regime_bar_entry=allow_regime_bar_entry,
    )

    donchian_entry_lookback = _req_int(
        st_donchian_tbl, "strategy.donchian_ema", "donchian_entry_lookback", min_val=2
    )
    donchian_exit_lookback = _req_int(
        st_donchian_tbl, "strategy.donchian_ema", "donchian_exit_lookback", min_val=2
    )
    if donchian_exit_lookback >= donchian_entry_lookback:
        raise ConfigError(
            f"strategy.donchian_ema: require donchian_exit_lookback < donchian_entry_lookback, "
            f"got {donchian_exit_lookback} >= {donchian_entry_lookback}"
        )
    donchian_ema = DonchianEmaConfig(
        ema_period=_req_int(st_donchian_tbl, "strategy.donchian_ema", "ema_period", min_val=2),
        donchian_entry_lookback=donchian_entry_lookback,
        donchian_exit_lookback=donchian_exit_lookback,
    )

    ichimoku = _parse_ichimoku_config(st_ichimoku_tbl, "strategy.ichimoku")

    keltner_breakout = KeltnerBreakoutConfig(
        trend_ema_period=_req_int(st_keltner_tbl, "strategy.keltner_breakout", "trend_ema_period", min_val=2),
        channel_ema_period=_req_int(st_keltner_tbl, "strategy.keltner_breakout", "channel_ema_period", min_val=2),
        channel_atr_period=_req_int(st_keltner_tbl, "strategy.keltner_breakout", "channel_atr_period", min_val=2),
        upper_atr_multiplier=_req_decimal(
            st_keltner_tbl, "strategy.keltner_breakout", "upper_atr_multiplier", gt=Decimal("0")
        ),
        exit_atr_multiplier=_req_decimal(
            st_keltner_tbl, "strategy.keltner_breakout", "exit_atr_multiplier", ge=Decimal("0")
        ),
    )

    rsi_min = _req_decimal(
        st_supertrend_tbl, "strategy.supertrend_rsi", "rsi_min", ge=Decimal("0"), lt=Decimal("100")
    )
    rsi_max = _req_decimal(
        st_supertrend_tbl, "strategy.supertrend_rsi", "rsi_max", gt=Decimal("0"), le=Decimal("100")
    )
    if rsi_min >= rsi_max:
        raise ConfigError(
            f"strategy.supertrend_rsi: require rsi_min < rsi_max, got {rsi_min} >= {rsi_max}"
        )
    supertrend_rsi = SupertrendRsiConfig(
        trend_ema_period=_req_int(st_supertrend_tbl, "strategy.supertrend_rsi", "trend_ema_period", min_val=2),
        st_atr_period=_req_int(st_supertrend_tbl, "strategy.supertrend_rsi", "st_atr_period", min_val=2),
        st_multiplier=_req_decimal(st_supertrend_tbl, "strategy.supertrend_rsi", "st_multiplier", gt=Decimal("0")),
        rsi_period=_req_int(st_supertrend_tbl, "strategy.supertrend_rsi", "rsi_period", min_val=2),
        rsi_min=rsi_min,
        rsi_max=rsi_max,
        require_fresh_flip=_req_bool(st_supertrend_tbl, "strategy.supertrend_rsi", "require_fresh_flip"),
    )

    fast_ema_period = _req_int(st_dual_ema_tbl, "strategy.dual_ema_adx", "fast_ema_period", min_val=2)
    slow_ema_period = _req_int(st_dual_ema_tbl, "strategy.dual_ema_adx", "slow_ema_period", min_val=2)
    if fast_ema_period >= slow_ema_period:
        raise ConfigError(
            f"strategy.dual_ema_adx: require fast_ema_period < slow_ema_period, "
            f"got {fast_ema_period} >= {slow_ema_period}"
        )
    dual_ema_adx = DualEmaAdxConfig(
        trend_ema_period=_req_int(st_dual_ema_tbl, "strategy.dual_ema_adx", "trend_ema_period", min_val=2),
        fast_ema_period=fast_ema_period,
        slow_ema_period=slow_ema_period,
        adx_period=_req_int(st_dual_ema_tbl, "strategy.dual_ema_adx", "adx_period", min_val=2),
        adx_threshold=_req_decimal(
            st_dual_ema_tbl, "strategy.dual_ema_adx", "adx_threshold", gt=Decimal("0"), lt=Decimal("100")
        ),
        require_fresh_signal=_req_bool(st_dual_ema_tbl, "strategy.dual_ema_adx", "require_fresh_signal"),
    )

    custom_rsi_min = _req_decimal(
        st_custom_tbl, "strategy.custom", "rsi_min", ge=Decimal("0"), lt=Decimal("100")
    )
    custom_rsi_max = _req_decimal(
        st_custom_tbl, "strategy.custom", "rsi_max", gt=Decimal("0"), le=Decimal("100")
    )
    if custom_rsi_min >= custom_rsi_max:
        raise ConfigError(
            f"strategy.custom: require rsi_min < rsi_max, got {custom_rsi_min} >= {custom_rsi_max}"
        )
    trail_step1_r = _req_decimal(st_custom_tbl, "strategy.custom", "trail_step1_r", gt=Decimal("0"))
    trail_step2_r = _req_decimal(st_custom_tbl, "strategy.custom", "trail_step2_r", gt=Decimal("0"))
    if trail_step1_r >= trail_step2_r:
        raise ConfigError(
            f"strategy.custom: require trail_step1_r < trail_step2_r, got {trail_step1_r} >= {trail_step2_r}"
        )
    trail_step1_atr_multiplier = _req_decimal(
        st_custom_tbl, "strategy.custom", "trail_step1_atr_multiplier", gt=Decimal("0")
    )
    trail_step2_atr_multiplier = _req_decimal(
        st_custom_tbl, "strategy.custom", "trail_step2_atr_multiplier", gt=Decimal("0")
    )
    custom = CustomStrategyConfig(
        trend_ema_period=_req_int(st_custom_tbl, "strategy.custom", "trend_ema_period", min_val=2),
        st_atr_period=_req_int(st_custom_tbl, "strategy.custom", "st_atr_period", min_val=2),
        st_multiplier=_req_decimal(st_custom_tbl, "strategy.custom", "st_multiplier", gt=Decimal("0")),
        rsi_period=_req_int(st_custom_tbl, "strategy.custom", "rsi_period", min_val=2),
        rsi_min=custom_rsi_min,
        rsi_max=custom_rsi_max,
        adx_period=_req_int(st_custom_tbl, "strategy.custom", "adx_period", min_val=2),
        adx_min=_req_decimal(
            st_custom_tbl, "strategy.custom", "adx_min", ge=Decimal("0"), lt=Decimal("100")
        ),
        require_di_bullish=_req_bool(st_custom_tbl, "strategy.custom", "require_di_bullish"),
        require_fresh_flip=_req_bool(st_custom_tbl, "strategy.custom", "require_fresh_flip"),
        trail_atr_multiplier=_req_decimal(
            st_custom_tbl, "strategy.custom", "trail_atr_multiplier", gt=Decimal("0")
        ),
        trail_step1_r=trail_step1_r,
        trail_step1_atr_multiplier=trail_step1_atr_multiplier,
        trail_step2_r=trail_step2_r,
        trail_step2_atr_multiplier=trail_step2_atr_multiplier,
    )

    psar_af_start = _req_decimal(
        st_psar_tbl, "strategy.parabolic_sar", "af_start", gt=Decimal("0"), le=Decimal("1")
    )
    psar_af_step = _req_decimal(
        st_psar_tbl, "strategy.parabolic_sar", "af_step", gt=Decimal("0"), le=Decimal("1")
    )
    psar_af_max = _req_decimal(
        st_psar_tbl, "strategy.parabolic_sar", "af_max", gt=Decimal("0"), le=Decimal("1")
    )
    if psar_af_start > psar_af_max:
        raise ConfigError(
            f"strategy.parabolic_sar: require af_start <= af_max, got {psar_af_start} > {psar_af_max}"
        )
    parabolic_sar = ParabolicSarConfig(
        trend_ema_period=_req_int(st_psar_tbl, "strategy.parabolic_sar", "trend_ema_period", min_val=2),
        af_start=psar_af_start,
        af_step=psar_af_step,
        af_max=psar_af_max,
        require_fresh_flip=_req_bool(st_psar_tbl, "strategy.parabolic_sar", "require_fresh_flip"),
        use_sar_as_trailing_stop=_req_bool(
            st_psar_tbl, "strategy.parabolic_sar", "use_sar_as_trailing_stop"
        ),
    )

    strategy = StrategyConfig(
        active_strategy=active_strategy,
        common=common,
        mtf=mtf_cfg,
        donchian_ema=donchian_ema,
        ichimoku=ichimoku,
        keltner_breakout=keltner_breakout,
        supertrend_rsi=supertrend_rsi,
        dual_ema_adx=dual_ema_adx,
        custom=custom,
        parabolic_sar=parabolic_sar,
    )
    active_warmup = _active_strategy_warmup_bars(strategy)
    if active_warmup + 2 > exchange.candles_per_page:
        raise ConfigError(
            f"Active strategy {active_strategy!r} requires {active_warmup + 2} candles "
            f"(warmup={active_warmup} + 2), exceeding exchange.candles_per_page ({exchange.candles_per_page})"
        )

    risk_per_trade_pct = _req_decimal(rk_tbl, "risk", "risk_per_trade_pct", gt=Decimal("0"), lt=Decimal("1"))
    max_open_positions = _req_int(rk_tbl, "risk", "max_open_positions", min_val=1)
    max_total_open_risk_pct = _req_decimal(
        rk_tbl, "risk", "max_total_open_risk_pct", gt=Decimal("0"), le=Decimal("1")
    )
    if max_total_open_risk_pct < risk_per_trade_pct:
        raise ConfigError(
            f"risk: require max_total_open_risk_pct >= risk_per_trade_pct, "
            f"got {max_total_open_risk_pct} < {risk_per_trade_pct}"
        )

    risk = RiskConfig(
        risk_per_trade_pct=risk_per_trade_pct,
        max_asset_notional_pct=_req_decimal(rk_tbl, "risk", "max_asset_notional_pct", gt=Decimal("0"), le=Decimal("1")),
        min_quote_reserve_pct=_req_decimal(rk_tbl, "risk", "min_quote_reserve_pct", ge=Decimal("0"), lt=Decimal("1")),
        min_notional_buffer_multiplier=_req_decimal(rk_tbl, "risk", "min_notional_buffer_multiplier", ge=Decimal("1")),
        max_open_positions=max_open_positions,
        max_total_open_risk_pct=max_total_open_risk_pct,
        daily_loss_halt_pct=_req_decimal(rk_tbl, "risk", "daily_loss_halt_pct", gt=Decimal("0"), lt=Decimal("1")),
        max_drawdown_halt_pct=_req_decimal(rk_tbl, "risk", "max_drawdown_halt_pct", gt=Decimal("0"), lt=Decimal("1")),
        max_consecutive_errors=_req_int(rk_tbl, "risk", "max_consecutive_errors", min_val=1),
    )

    execution = ExecutionConfig(
        ioc_slippage_cap_pct=_req_decimal(exec_tbl, "execution", "ioc_slippage_cap_pct", ge=Decimal("0"), lt=Decimal("0.2")),
        smart_order_retries=_req_int(exec_tbl, "execution", "smart_order_retries", min_val=0),
        lock_ttl_seconds=_req_int(exec_tbl, "execution", "lock_ttl_seconds", min_val=30),
        confirm_nonce_ttl_seconds=_req_int(exec_tbl, "execution", "confirm_nonce_ttl_seconds", min_val=10),
        confirm_nonce_bytes=_req_int(exec_tbl, "execution", "confirm_nonce_bytes", min_val=4, max_val=32),
        smart_order_retry_delay_seconds=_req_float(
            exec_tbl, "execution", "smart_order_retry_delay_seconds", min_val=0.0, max_val=30.0
        ),
    )

    memory_mb = _req_int(fb_tbl, "firebase", "memory_mb", min_val=128)
    if memory_mb not in VALID_FIREBASE_MEMORY_MB:
        raise ConfigError(
            f"firebase.memory_mb must be one of {sorted(VALID_FIREBASE_MEMORY_MB)}, got {memory_mb}"
        )
    schedule_cron = _req_str(fb_tbl, "firebase", "schedule_cron")
    if len(schedule_cron.split()) != 5:
        raise ConfigError(
            f"firebase.schedule_cron must be a standard 5-field cron expression, got {schedule_cron!r}"
        )
    schedule_timezone = _req_str(fb_tbl, "firebase", "schedule_timezone")
    try:
        ZoneInfo(schedule_timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(f"Invalid firebase.schedule_timezone {schedule_timezone!r}: {exc}") from exc

    firebase = FirebaseConfig(
        region=_req_str(fb_tbl, "firebase", "region"),
        schedule_cron=schedule_cron,
        schedule_timezone=schedule_timezone,
        max_instances=_req_int(fb_tbl, "firebase", "max_instances", min_val=1, max_val=10),
        cycle_timeout_seconds=_req_int(fb_tbl, "firebase", "cycle_timeout_seconds", min_val=30, max_val=3600),
        webhook_timeout_seconds=_req_int(fb_tbl, "firebase", "webhook_timeout_seconds", min_val=5, max_val=540),
        memory_mb=memory_mb,
        exchange_secret_name=_req_str(fb_tbl, "firebase", "exchange_secret_name"),
        ops_secret_name=_req_str(fb_tbl, "firebase", "ops_secret_name"),
    )

    paper = PaperConfig(
        initial_capital_usdt=_req_decimal(paper_tbl, "paper", "initial_capital_usdt", gt=Decimal("0")),
        taker_fee_pct=_req_decimal(paper_tbl, "paper", "taker_fee_pct", ge=Decimal("0"), lt=Decimal("0.1")),
        slippage_pct=_req_decimal(paper_tbl, "paper", "slippage_pct", ge=Decimal("0"), lt=Decimal("0.1")),
    )

    llm_retry_backoff = _req_float(llm_tbl, "llm", "retry_backoff_seconds", min_val=0.0)
    llm_max_retry_delay = _req_float(llm_tbl, "llm", "max_retry_delay_seconds", min_val=0.0)
    if llm_max_retry_delay < llm_retry_backoff:
        raise ConfigError(
            f"llm.max_retry_delay_seconds ({llm_max_retry_delay}) must be >= "
            f"llm.retry_backoff_seconds ({llm_retry_backoff})"
        )
    allowed_risk_flags = _req_str_list(llm_tbl, "llm", "allowed_risk_flags")
    _check_unique(allowed_risk_flags, "llm.allowed_risk_flags")
    thinking_level = _req_str(llm_tbl, "llm", "thinking_level").upper()
    if thinking_level not in VALID_LLM_THINKING_LEVELS:
        raise ConfigError(
            f"llm.thinking_level must be one of {sorted(VALID_LLM_THINKING_LEVELS)}, got {thinking_level!r}"
        )

    llm = LlmConfig(
        model_id=_req_str(llm_tbl, "llm", "model_id"),
        temperature=_req_float(llm_tbl, "llm", "temperature", min_val=0.0, max_val=2.0),
        thinking_level=thinking_level,
        timeout_seconds=_req_int(llm_tbl, "llm", "timeout_seconds", min_val=1, max_val=120),
        max_output_tokens=_req_int(llm_tbl, "llm", "max_output_tokens", min_val=64, max_val=4096),
        health_max_output_tokens=_req_int(llm_tbl, "llm", "health_max_output_tokens", min_val=16, max_val=256),
        rate_limit_requests_per_second=_req_float(
            llm_tbl, "llm", "rate_limit_requests_per_second", min_val=0.001
        ),
        rate_limit_burst=_req_int(llm_tbl, "llm", "rate_limit_burst", min_val=1),
        max_retries=_req_int(llm_tbl, "llm", "max_retries", min_val=0, max_val=5),
        retry_backoff_seconds=llm_retry_backoff,
        max_retry_delay_seconds=llm_max_retry_delay,
        max_rationale_chars=_req_int(llm_tbl, "llm", "max_rationale_chars", min_val=50, max_val=2000),
        allowed_risk_flags=allowed_risk_flags,
    )

    news_kw_tbl = _require_section(news_tbl, "asset_keywords")
    asset_keywords: dict[str, tuple[str, ...]] = {}
    for sym in watchlist:
        base_asset = sym.removesuffix(expected_suffix)
        asset_keywords[base_asset] = _req_str_list(news_kw_tbl, "news.asset_keywords", base_asset)

    raw_feeds = _require_key(news_tbl, "news", "feeds")
    if not isinstance(raw_feeds, list) or not raw_feeds:
        raise ConfigError("news.feeds must be a non-empty list of feed tables")
    feeds: list[NewsFeedConfig] = []
    for idx, feed_tbl in enumerate(raw_feeds):
        if not isinstance(feed_tbl, dict):
            raise ConfigError(f"news.feeds[{idx}] must be a table")
        sec = f"news.feeds[{idx}]"
        feeds.append(
            NewsFeedConfig(
                name=_req_str(feed_tbl, sec, "name"),
                url=_req_url(feed_tbl, sec, "url"),
            )
        )
    _check_unique(tuple(f.name for f in feeds), "news.feeds.name")
    _check_unique(tuple(f.url for f in feeds), "news.feeds.url")
    min_successful_feeds = _req_int(news_tbl, "news", "min_successful_feeds", min_val=1)
    if min_successful_feeds > len(feeds):
        raise ConfigError(
            f"news.min_successful_feeds ({min_successful_feeds}) cannot exceed len(news.feeds) ({len(feeds)})"
        )
    news = NewsConfig(
        lookback_hours=_req_int(news_tbl, "news", "lookback_hours", min_val=1, max_val=168),
        request_timeout_seconds=_req_int(news_tbl, "news", "request_timeout_seconds", min_val=1, max_val=60),
        max_headlines_total=_req_int(news_tbl, "news", "max_headlines_total", min_val=1, max_val=100),
        max_headline_chars=_req_int(news_tbl, "news", "max_headline_chars", min_val=40, max_val=1000),
        min_successful_feeds=min_successful_feeds,
        rate_limit_requests_per_second=_req_float(
            news_tbl, "news", "rate_limit_requests_per_second", min_val=0.001
        ),
        rate_limit_burst=_req_int(news_tbl, "news", "rate_limit_burst", min_val=1),
        rate_limit_429_cooldown_seconds=_req_float(
            news_tbl, "news", "rate_limit_429_cooldown_seconds", min_val=0.1, max_val=120.0
        ),
        global_keywords=_req_str_list(news_tbl, "news", "global_keywords"),
        asset_keywords=asset_keywords,
        feeds=tuple(feeds),
    )

    tg_retry_backoff = _req_float(tg_tbl, "telegram", "retry_backoff_seconds", min_val=0.0)
    tg_max_retry_delay = _req_float(tg_tbl, "telegram", "max_retry_delay_seconds", min_val=0.0)
    if tg_max_retry_delay < tg_retry_backoff:
        raise ConfigError(
            f"telegram.max_retry_delay_seconds ({tg_max_retry_delay}) must be >= "
            f"telegram.retry_backoff_seconds ({tg_retry_backoff})"
        )
    llm_history_limit = _req_int(tg_tbl, "telegram", "llm_history_limit", min_val=1, max_val=20)
    llm_stats_sample_limit = _req_int(tg_tbl, "telegram", "llm_stats_sample_limit", min_val=1, max_val=500)
    if llm_stats_sample_limit < llm_history_limit:
        raise ConfigError(
            f"telegram.llm_stats_sample_limit ({llm_stats_sample_limit}) must be >= "
            f"telegram.llm_history_limit ({llm_history_limit})"
        )

    telegram = TelegramConfig(
        api_base_url=_req_url(tg_tbl, "telegram", "api_base_url").rstrip("/"),
        request_timeout_seconds=_req_int(tg_tbl, "telegram", "request_timeout_seconds", min_val=1, max_val=60),
        max_retries=_req_int(tg_tbl, "telegram", "max_retries", min_val=0, max_val=5),
        retry_backoff_seconds=tg_retry_backoff,
        max_retry_delay_seconds=tg_max_retry_delay,
        rate_limit_requests_per_second=_req_float(
            tg_tbl, "telegram", "rate_limit_requests_per_second", min_val=0.001
        ),
        rate_limit_burst=_req_int(tg_tbl, "telegram", "rate_limit_burst", min_val=1),
        max_message_chars=_req_int(tg_tbl, "telegram", "max_message_chars", min_val=200, max_val=4096),
        max_webhook_payload_bytes=_req_int(
            tg_tbl, "telegram", "max_webhook_payload_bytes", min_val=1024, max_val=1048576
        ),
        daily_heartbeat_utc_hour=_req_int(
            tg_tbl, "telegram", "daily_heartbeat_utc_hour", min_val=-1, max_val=23
        ),
        llm_history_limit=llm_history_limit,
        llm_stats_sample_limit=llm_stats_sample_limit,
        health_cycle_max_age_multiplier=_req_float(
            tg_tbl, "telegram", "health_cycle_max_age_multiplier", min_val=1.01
        ),
    )

    wf_train_days = _req_int(bt_tbl, "backtest", "walk_forward_train_days", min_val=1)
    wf_test_days = _req_int(bt_tbl, "backtest", "walk_forward_test_days", min_val=1)
    wf_step_days = _req_int(bt_tbl, "backtest", "walk_forward_step_days", min_val=1)
    wf_train_bars, wf_test_bars, wf_step_bars = _compute_walk_forward_bars(
        train_days=wf_train_days,
        test_days=wf_test_days,
        step_days=wf_step_days,
        candle_interval=candle_interval,
        candle_interval_seconds=candle_interval_seconds,
    )

    bt_regimes_tbl = _require_section(bt_tbl, "regimes")
    bull_thresh = _req_decimal(bt_regimes_tbl, "backtest.regimes", "bull_return_threshold_pct")
    bear_thresh = _req_decimal(bt_regimes_tbl, "backtest.regimes", "bear_return_threshold_pct")
    if bear_thresh >= bull_thresh:
        raise ConfigError(
            f"backtest.regimes: require bear_return_threshold_pct < bull_return_threshold_pct, "
            f"got {bear_thresh} >= {bull_thresh}"
        )
    regimes_cfg = RegimeDiagnosticConfig(
        bull_return_threshold_pct=bull_thresh,
        bear_return_threshold_pct=bear_thresh,
        segment_days=_req_int(bt_regimes_tbl, "backtest.regimes", "segment_days", min_val=7),
    )

    bt_research_tbl = _require_section(bt_tbl, "research_history")
    rh_start_date = _req_str(bt_research_tbl, "backtest.research_history", "start_date_utc")
    try:
        date.fromisoformat(rh_start_date)
    except ValueError as exc:
        raise ConfigError(
            f"backtest.research_history.start_date_utc must be ISO YYYY-MM-DD, got {rh_start_date!r}"
        ) from exc
    rh_intervals = _req_str_list(bt_research_tbl, "backtest.research_history", "intervals")
    _check_unique(rh_intervals, "backtest.research_history.intervals")
    for iv in rh_intervals:
        if iv not in VALID_RESEARCH_INTERVALS:
            raise ConfigError(
                f"backtest.research_history.intervals contains unsupported interval {iv!r}; "
                f"valid: {sorted(VALID_RESEARCH_INTERVALS)}"
            )
    rh_retry_backoff = _req_float(
        bt_research_tbl, "backtest.research_history", "retry_backoff_seconds", min_val=0.0
    )
    rh_max_retry_delay = _req_float(
        bt_research_tbl, "backtest.research_history", "max_retry_delay_seconds", min_val=0.0
    )
    if rh_max_retry_delay < rh_retry_backoff:
        raise ConfigError(
            f"backtest.research_history.max_retry_delay_seconds ({rh_max_retry_delay}) must be >= "
            f"backtest.research_history.retry_backoff_seconds ({rh_retry_backoff})"
        )
    rh_sym_map_tbl = _require_section(bt_research_tbl, "symbol_map")
    rh_symbol_map: dict[str, str] = {}
    for sym in watchlist:
        rh_symbol_map[sym] = _req_str(rh_sym_map_tbl, "backtest.research_history.symbol_map", sym)

    research_history_cfg = ResearchHistoryConfig(
        enabled=_req_bool(bt_research_tbl, "backtest.research_history", "enabled"),
        base_url=_req_url(bt_research_tbl, "backtest.research_history", "base_url").rstrip("/"),
        candles_dir=_req_str(bt_research_tbl, "backtest.research_history", "candles_dir"),
        start_date_utc=rh_start_date,
        intervals=rh_intervals,
        candles_per_page=_req_int(
            bt_research_tbl, "backtest.research_history", "candles_per_page", min_val=1, max_val=1000
        ),
        request_timeout_seconds=_req_int(
            bt_research_tbl, "backtest.research_history", "request_timeout_seconds", min_val=1
        ),
        max_retries=_req_int(bt_research_tbl, "backtest.research_history", "max_retries", min_val=0),
        retry_backoff_seconds=rh_retry_backoff,
        max_retry_delay_seconds=rh_max_retry_delay,
        rate_limit_requests_per_second=_req_float(
            bt_research_tbl, "backtest.research_history", "rate_limit_requests_per_second", min_val=0.001
        ),
        rate_limit_burst=_req_int(
            bt_research_tbl, "backtest.research_history", "rate_limit_burst", min_val=1
        ),
        symbol_map=rh_symbol_map,
    )

    backtest = BacktestConfig(
        initial_capital_usdt=_req_decimal(bt_tbl, "backtest", "initial_capital_usdt", gt=Decimal("0")),
        taker_fee_pct=_req_decimal(bt_tbl, "backtest", "taker_fee_pct", ge=Decimal("0"), lt=Decimal("0.1")),
        slippage_pct=_req_decimal(bt_tbl, "backtest", "slippage_pct", ge=Decimal("0"), lt=Decimal("0.1")),
        history_days=_req_int(bt_tbl, "backtest", "history_days", min_val=30),
        candles_dir=_req_str(bt_tbl, "backtest", "candles_dir"),
        report_path=_req_str(bt_tbl, "backtest", "report_path"),
        trades_report_path=_req_str(bt_tbl, "backtest", "trades_report_path"),
        walk_forward_train_days=wf_train_days,
        walk_forward_test_days=wf_test_days,
        walk_forward_step_days=wf_step_days,
        walk_forward_train_bars=wf_train_bars,
        walk_forward_test_bars=wf_test_bars,
        walk_forward_step_bars=wf_step_bars,
        sensitivity_entry_lookbacks=_req_int_list(bt_tbl, "backtest", "sensitivity_entry_lookbacks", min_val=2),
        sensitivity_exit_lookbacks=_req_int_list(bt_tbl, "backtest", "sensitivity_exit_lookbacks", min_val=2),
        sensitivity_atr_multipliers=_req_decimal_list(bt_tbl, "backtest", "sensitivity_atr_multipliers", gt=Decimal("0")),
        sensitivity_cooldown_bars=_req_int_list(bt_tbl, "backtest", "sensitivity_cooldown_bars", min_val=0),
        canary_test_capitals_usdt=_req_decimal_list(bt_tbl, "backtest", "canary_test_capitals_usdt", gt=Decimal("0")),
        no_loss_profit_factor_cap=_req_decimal(
            bt_tbl, "backtest", "no_loss_profit_factor_cap", gt=Decimal("0")
        ),
        sensitivity_top_n=_req_int(bt_tbl, "backtest", "sensitivity_top_n", min_val=1, max_val=50),
        min_viable_canary_trades=_req_int(bt_tbl, "backtest", "min_viable_canary_trades", min_val=1),
        sharpe_annualization_days=_req_int(bt_tbl, "backtest", "sharpe_annualization_days", min_val=1),
        sharpe_risk_free_rate_annual=_req_decimal(
            bt_tbl, "backtest", "sharpe_risk_free_rate_annual", ge=Decimal("0"), lt=Decimal("1")
        ),
        bootstrap_iterations=_req_int(bt_tbl, "backtest", "bootstrap_iterations", min_val=100),
        bootstrap_seed=_req_int(bt_tbl, "backtest", "bootstrap_seed", min_val=0),
        regimes=regimes_cfg,
        research_history=research_history_cfg,
    )

    cmp_strategies = _req_str_list(cmp_tbl, "comparison", "strategies")
    _check_unique(cmp_strategies, "comparison.strategies")
    for strat_name in cmp_strategies:
        if strat_name not in VALID_STRATEGIES:
            raise ConfigError(
                f"comparison.strategies contains unknown strategy {strat_name!r}; "
                f"valid: {sorted(VALID_STRATEGIES)}"
            )

    w_ret = _req_decimal(cmp_tbl, "comparison", "weight_total_return", ge=Decimal("0"), le=Decimal("1"))
    w_cal = _req_decimal(cmp_tbl, "comparison", "weight_calmar", ge=Decimal("0"), le=Decimal("1"))
    w_pf = _req_decimal(cmp_tbl, "comparison", "weight_profit_factor", ge=Decimal("0"), le=Decimal("1"))
    w_oos_r = _req_decimal(cmp_tbl, "comparison", "weight_oos_avg_return", ge=Decimal("0"), le=Decimal("1"))
    w_oos_p = _req_decimal(cmp_tbl, "comparison", "weight_oos_positive_ratio", ge=Decimal("0"), le=Decimal("1"))
    weight_sum = w_ret + w_cal + w_pf + w_oos_r + w_oos_p
    if weight_sum != Decimal("1"):
        raise ConfigError(f"comparison scorecard weights must sum to 1.0, got {weight_sum}")

    raw_presets = _require_key(cmp_tbl, "comparison", "ichimoku_presets")
    if not isinstance(raw_presets, list) or not raw_presets:
        raise ConfigError("comparison.ichimoku_presets must be a non-empty list of preset tables")
    presets: list[IchimokuPresetConfig] = []
    for idx, preset_tbl in enumerate(raw_presets):
        if not isinstance(preset_tbl, dict):
            raise ConfigError(f"comparison.ichimoku_presets[{idx}] must be a table")
        section_label = f"comparison.ichimoku_presets[{idx}]"
        label = _req_str(preset_tbl, section_label, "label")
        presets.append(
            IchimokuPresetConfig(
                label=label,
                params=_parse_ichimoku_config(preset_tbl, section_label),
            )
        )
    _check_unique(tuple(p.label for p in presets), "comparison.ichimoku_presets.label")

    raw_matrix = _require_key(cmp_tbl, "comparison", "timeframe_matrix")
    if not isinstance(raw_matrix, list) or not raw_matrix:
        raise ConfigError("comparison.timeframe_matrix must be a non-empty list of preset tables")
    matrix_presets: list[TimeframePresetConfig] = []
    for idx, m_tbl in enumerate(raw_matrix):
        if not isinstance(m_tbl, dict):
            raise ConfigError(f"comparison.timeframe_matrix[{idx}] must be a table")
        m_sec = f"comparison.timeframe_matrix[{idx}]"
        m_label = _req_str(m_tbl, m_sec, "label")
        m_interval = _req_str(m_tbl, m_sec, "candle_interval")
        if m_interval not in POLONIEX_CANDLE_INTERVAL_SECONDS:
            raise ConfigError(
                f"{m_sec}.candle_interval must be one of {sorted(POLONIEX_CANDLE_INTERVAL_SECONDS)}, "
                f"got {m_interval!r}"
            )
        m_mtf = _req_bool(m_tbl, m_sec, "mtf_enabled")
        m_reg_interval = _req_str(m_tbl, m_sec, "regime_interval")
        if m_reg_interval not in POLONIEX_CANDLE_INTERVAL_SECONDS:
            raise ConfigError(
                f"{m_sec}.regime_interval must be one of {sorted(POLONIEX_CANDLE_INTERVAL_SECONDS)}, "
                f"got {m_reg_interval!r}"
            )
        m_allow_reg = _req_bool(m_tbl, m_sec, "allow_regime_bar_entry")
        if m_mtf:
            m_iv_sec = POLONIEX_CANDLE_INTERVAL_SECONDS[m_interval]
            m_reg_sec = POLONIEX_CANDLE_INTERVAL_SECONDS[m_reg_interval]
            if m_reg_sec <= m_iv_sec or (m_reg_sec % m_iv_sec) != 0:
                raise ConfigError(
                    f"{m_sec}: regime_interval ({m_reg_interval}) must be a strictly larger integer "
                    f"multiple of candle_interval ({m_interval}) when mtf_enabled = true"
                )
        matrix_presets.append(
            TimeframePresetConfig(
                label=m_label,
                candle_interval=m_interval,
                mtf_enabled=m_mtf,
                regime_interval=m_reg_interval,
                allow_regime_bar_entry=m_allow_reg,
            )
        )
    _check_unique(tuple(p.label for p in matrix_presets), "comparison.timeframe_matrix.label")

    comparison = ComparisonConfig(
        strategies=cmp_strategies,
        report_path=_req_str(cmp_tbl, "comparison", "report_path"),
        stress_slippage_levels=_req_decimal_list(
            cmp_tbl, "comparison", "stress_slippage_levels", gt=Decimal("0")
        ),
        weight_total_return=w_ret,
        weight_calmar=w_cal,
        weight_profit_factor=w_pf,
        weight_oos_avg_return=w_oos_r,
        weight_oos_positive_ratio=w_oos_p,
        profit_factor_cap=_req_decimal(cmp_tbl, "comparison", "profit_factor_cap", gt=Decimal("0")),
        ichimoku_presets=tuple(presets),
        enable_timeframe_matrix=_req_bool(cmp_tbl, "comparison", "enable_timeframe_matrix"),
        timeframe_matrix=tuple(matrix_presets),
    )

    opt_strategies = _req_str_list(opt_tbl, "optimizer", "strategies")
    _check_unique(opt_strategies, "optimizer.strategies")
    for strat_name in opt_strategies:
        if strat_name not in VALID_STRATEGIES:
            raise ConfigError(
                f"optimizer.strategies contains unknown strategy {strat_name!r}; "
                f"valid: {sorted(VALID_STRATEGIES)}"
            )
    opt_don_tbl = _require_section(opt_tbl, "donchian_ema")
    opt_kel_tbl = _require_section(opt_tbl, "keltner_breakout")
    opt_st_tbl = _require_section(opt_tbl, "supertrend_rsi")
    opt_de_tbl = _require_section(opt_tbl, "dual_ema_adx")
    opt_ich_tbl = _require_section(opt_tbl, "ichimoku")
    opt_custom_tbl = _require_section(opt_tbl, "custom")
    opt_psar_tbl = _require_section(opt_tbl, "parabolic_sar")

    raw_period_sets = _require_key(opt_ich_tbl, "optimizer.ichimoku", "period_sets")
    if not isinstance(raw_period_sets, list) or not raw_period_sets:
        raise ConfigError("optimizer.ichimoku.period_sets must be a non-empty list")
    ich_period_sets: list[IchimokuPeriodSet] = []
    for idx, ps_tbl in enumerate(raw_period_sets):
        if not isinstance(ps_tbl, dict):
            raise ConfigError(f"optimizer.ichimoku.period_sets[{idx}] must be a table")
        ps_sec = f"optimizer.ichimoku.period_sets[{idx}]"
        tenkan_period, kijun_period, senkou_b_period, displacement = _parse_ichimoku_periods(
            ps_tbl, ps_sec
        )
        ich_period_sets.append(
            IchimokuPeriodSet(
                label=_req_str(ps_tbl, ps_sec, "label"),
                tenkan_period=tenkan_period,
                kijun_period=kijun_period,
                senkou_b_period=senkou_b_period,
                displacement=displacement,
            )
        )
    _check_unique(tuple(ps.label for ps in ich_period_sets), "optimizer.ichimoku.period_sets.label")
    ich_exit_modes = _req_str_list(opt_ich_tbl, "optimizer.ichimoku", "exit_modes")
    for mode in ich_exit_modes:
        if mode not in VALID_ICHIMOKU_EXIT_MODES:
            raise ConfigError(
                f"optimizer.ichimoku.exit_modes contains invalid mode {mode!r}"
            )

    calmar_score_min = _req_decimal(opt_tbl, "optimizer", "calmar_score_min")
    calmar_score_max = _req_decimal(opt_tbl, "optimizer", "calmar_score_max")
    if calmar_score_min >= calmar_score_max:
        raise ConfigError(
            f"optimizer: require calmar_score_min < calmar_score_max, "
            f"got {calmar_score_min} >= {calmar_score_max}"
        )

    opt_don_entries = _req_int_list(opt_don_tbl, "optimizer.donchian_ema", "entry_lookbacks", min_val=2)
    opt_don_exits = _req_int_list(opt_don_tbl, "optimizer.donchian_ema", "exit_lookbacks", min_val=2)
    if not any(ext < ent for ent in opt_don_entries for ext in opt_don_exits):
        raise ConfigError(
            "optimizer.donchian_ema: require at least one exit_lookback < entry_lookback pair"
        )

    opt_rsi_mins = _req_decimal_list(
        opt_st_tbl, "optimizer.supertrend_rsi", "rsi_mins", gt=None, ge=Decimal("0"), lt=Decimal("100")
    )
    opt_rsi_maxs = _req_decimal_list(
        opt_st_tbl, "optimizer.supertrend_rsi", "rsi_maxs", gt=Decimal("0"), le=Decimal("100")
    )
    if not any(r_min < r_max for r_min in opt_rsi_mins for r_max in opt_rsi_maxs):
        raise ConfigError(
            "optimizer.supertrend_rsi: require at least one rsi_min < rsi_max pair"
        )

    opt_fast_emas = _req_int_list(opt_de_tbl, "optimizer.dual_ema_adx", "fast_ema_periods", min_val=2)
    opt_slow_emas = _req_int_list(opt_de_tbl, "optimizer.dual_ema_adx", "slow_ema_periods", min_val=2)
    if not any(fast < slow for fast in opt_fast_emas for slow in opt_slow_emas):
        raise ConfigError(
            "optimizer.dual_ema_adx: require at least one fast_ema_period < slow_ema_period pair"
        )

    opt_psar_af_starts = _req_decimal_list(
        opt_psar_tbl, "optimizer.parabolic_sar", "af_starts", gt=Decimal("0"), le=Decimal("1")
    )
    opt_psar_af_steps = _req_decimal_list(
        opt_psar_tbl, "optimizer.parabolic_sar", "af_steps", gt=Decimal("0"), le=Decimal("1")
    )
    opt_psar_af_maxs = _req_decimal_list(
        opt_psar_tbl, "optimizer.parabolic_sar", "af_maxs", gt=Decimal("0"), le=Decimal("1")
    )
    if not any(s <= m for s in opt_psar_af_starts for m in opt_psar_af_maxs):
        raise ConfigError("optimizer.parabolic_sar: require at least one af_start <= af_max pair")

    min_train_trades = _req_int(opt_tbl, "optimizer", "min_train_trades", min_val=1)
    wf_mode = _req_str(opt_tbl, "optimizer", "walk_forward_mode").lower()
    if wf_mode not in VALID_WALK_FORWARD_MODES:
        raise ConfigError(
            f"optimizer.walk_forward_mode must be one of {sorted(VALID_WALK_FORWARD_MODES)}, got {wf_mode!r}"
        )
    wf_min_train_trades = _req_int(
        opt_tbl, "optimizer", "walk_forward_min_train_trades", min_val=1, max_val=min_train_trades
    )

    optimizer = OptimizerConfig(
        strategies=opt_strategies,
        report_path=_req_str(opt_tbl, "optimizer", "report_path"),
        train_ratio=_req_decimal(opt_tbl, "optimizer", "train_ratio", gt=Decimal("0.3"), lt=Decimal("0.9")),
        min_train_trades=min_train_trades,
        max_train_drawdown_pct=_req_decimal(
            opt_tbl, "optimizer", "max_train_drawdown_pct", gt=Decimal("0"), le=Decimal("100")
        ),
        min_neighbor_profitable_ratio=_req_decimal(
            opt_tbl, "optimizer", "min_neighbor_profitable_ratio", ge=Decimal("0"), le=Decimal("1")
        ),
        top_candidates_to_show=_req_int(opt_tbl, "optimizer", "top_candidates_to_show", min_val=1, max_val=10),
        calmar_score_min=calmar_score_min,
        calmar_score_max=calmar_score_max,
        profit_factor_score_max=_req_decimal(opt_tbl, "optimizer", "profit_factor_score_max", gt=Decimal("1")),
        caution_max_holdout_drawdown_pct=_req_decimal(
            opt_tbl, "optimizer", "caution_max_holdout_drawdown_pct", gt=Decimal("0"), le=Decimal("100")
        ),
        min_holdout_trades=_req_int(opt_tbl, "optimizer", "min_holdout_trades", min_val=1),
        min_holdout_sharpe=_req_decimal(opt_tbl, "optimizer", "min_holdout_sharpe"),
        max_bootstrap_p_value=_req_decimal(
            opt_tbl, "optimizer", "max_bootstrap_p_value", gt=Decimal("0"), le=Decimal("1")
        ),
        walk_forward_enabled=_req_bool(opt_tbl, "optimizer", "walk_forward_enabled"),
        walk_forward_mode=wf_mode,
        walk_forward_min_train_trades=wf_min_train_trades,
        walk_forward_min_folds=_req_int(opt_tbl, "optimizer", "walk_forward_min_folds", min_val=1),
        walk_forward_min_positive_fold_ratio=_req_decimal(
            opt_tbl, "optimizer", "walk_forward_min_positive_fold_ratio", ge=Decimal("0"), le=Decimal("1")
        ),
        max_workers=_req_int(opt_tbl, "optimizer", "max_workers", min_val=1, max_val=32),
        donchian_ema=DonchianGridConfig(
            ema_periods=_req_int_list(opt_don_tbl, "optimizer.donchian_ema", "ema_periods", min_val=2),
            entry_lookbacks=opt_don_entries,
            exit_lookbacks=opt_don_exits,
        ),
        keltner_breakout=KeltnerGridConfig(
            trend_ema_periods=_req_int_list(opt_kel_tbl, "optimizer.keltner_breakout", "trend_ema_periods", min_val=2),
            channel_ema_periods=_req_int_list(opt_kel_tbl, "optimizer.keltner_breakout", "channel_ema_periods", min_val=2),
            upper_atr_multipliers=_req_decimal_list(
                opt_kel_tbl, "optimizer.keltner_breakout", "upper_atr_multipliers", gt=Decimal("0")
            ),
            exit_atr_multipliers=_req_decimal_list(
                opt_kel_tbl, "optimizer.keltner_breakout", "exit_atr_multipliers", gt=None, ge=Decimal("0")
            ),
        ),
        supertrend_rsi=SupertrendRsiGridConfig(
            trend_ema_periods=_req_int_list(opt_st_tbl, "optimizer.supertrend_rsi", "trend_ema_periods", min_val=2),
            st_atr_periods=_req_int_list(opt_st_tbl, "optimizer.supertrend_rsi", "st_atr_periods", min_val=2),
            st_multipliers=_req_decimal_list(
                opt_st_tbl, "optimizer.supertrend_rsi", "st_multipliers", gt=Decimal("0")
            ),
            rsi_mins=opt_rsi_mins,
            rsi_maxs=opt_rsi_maxs,
        ),
        dual_ema_adx=DualEmaAdxGridConfig(
            trend_ema_periods=_req_int_list(opt_de_tbl, "optimizer.dual_ema_adx", "trend_ema_periods", min_val=2),
            fast_ema_periods=opt_fast_emas,
            slow_ema_periods=opt_slow_emas,
            adx_thresholds=_req_decimal_list(
                opt_de_tbl, "optimizer.dual_ema_adx", "adx_thresholds", gt=Decimal("0"), lt=Decimal("100")
            ),
        ),
        ichimoku=IchimokuGridConfig(
            period_sets=tuple(ich_period_sets),
            require_bullish_future_kumo=_req_bool_list(
                opt_ich_tbl, "optimizer.ichimoku", "require_bullish_future_kumo"
            ),
            require_chikou_above_price=_req_bool_list(
                opt_ich_tbl, "optimizer.ichimoku", "require_chikou_above_price"
            ),
            exit_modes=ich_exit_modes,
        ),
        custom=CustomGridConfig(
            trend_ema_periods=_req_int_list(opt_custom_tbl, "optimizer.custom", "trend_ema_periods", min_val=2),
            st_multipliers=_req_decimal_list(
                opt_custom_tbl, "optimizer.custom", "st_multipliers", gt=Decimal("0")
            ),
            adx_mins=_req_decimal_list(
                opt_custom_tbl, "optimizer.custom", "adx_mins", gt=None, ge=Decimal("0"), lt=Decimal("100")
            ),
            trail_atr_multipliers=_req_decimal_list(
                opt_custom_tbl, "optimizer.custom", "trail_atr_multipliers", gt=Decimal("0")
            ),
        ),
        parabolic_sar=ParabolicSarGridConfig(
            trend_ema_periods=_req_int_list(
                opt_psar_tbl, "optimizer.parabolic_sar", "trend_ema_periods", min_val=2
            ),
            af_starts=opt_psar_af_starts,
            af_steps=opt_psar_af_steps,
            af_maxs=opt_psar_af_maxs,
        ),
    )

    return AgentConfig(
        exchange=exchange,
        strategy=strategy,
        risk=risk,
        execution=execution,
        firebase=firebase,
        paper=paper,
        llm=llm,
        news=news,
        telegram=telegram,
        backtest=backtest,
        comparison=comparison,
        optimizer=optimizer,
    )


def with_timeframe_preset(cfg: AgentConfig, preset: TimeframePresetConfig) -> AgentConfig:
    """Return a cloned AgentConfig with timeframe intervals and derived walk-forward bars updated atomically."""
    if preset.candle_interval not in POLONIEX_CANDLE_INTERVAL_SECONDS:
        raise ConfigError(f"Unsupported preset candle_interval: {preset.candle_interval!r}")
    if preset.regime_interval not in POLONIEX_CANDLE_INTERVAL_SECONDS:
        raise ConfigError(f"Unsupported preset regime_interval: {preset.regime_interval!r}")

    interval_sec = POLONIEX_CANDLE_INTERVAL_SECONDS[preset.candle_interval]
    regime_sec = POLONIEX_CANDLE_INTERVAL_SECONDS[preset.regime_interval]
    if preset.mtf_enabled and (regime_sec <= interval_sec or (regime_sec % interval_sec) != 0):
        raise ConfigError(
            f"Preset {preset.label!r}: regime_interval ({preset.regime_interval}) must be a strictly "
            f"larger integer multiple of candle_interval ({preset.candle_interval})"
        )

    wf_train_bars, wf_test_bars, wf_step_bars = _compute_walk_forward_bars(
        train_days=cfg.backtest.walk_forward_train_days,
        test_days=cfg.backtest.walk_forward_test_days,
        step_days=cfg.backtest.walk_forward_step_days,
        candle_interval=preset.candle_interval,
        candle_interval_seconds=interval_sec,
    )

    return replace(
        cfg,
        exchange=replace(
            cfg.exchange,
            candle_interval=preset.candle_interval,
            candle_interval_seconds=interval_sec,
        ),
        strategy=replace(
            cfg.strategy,
            mtf=replace(
                cfg.strategy.mtf,
                enabled=preset.mtf_enabled,
                regime_interval=preset.regime_interval,
                regime_interval_seconds=regime_sec,
                allow_regime_bar_entry=preset.allow_regime_bar_entry,
            ),
        ),
        backtest=replace(
            cfg.backtest,
            walk_forward_train_bars=wf_train_bars,
            walk_forward_test_bars=wf_test_bars,
            walk_forward_step_bars=wf_step_bars,
        ),
    )
