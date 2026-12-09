# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-08 16:00 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2024-10-20` to `2026-04-18` (13074 bars) | Equal-Weight B&H: `-17.02%` (MaxDD `61.34%`)
- **Untouched Holdout Window (30%):** `2026-04-18` to `2026-12-08` (5604 bars) | Equal-Weight B&H: `-32.70%` (MaxDD `53.51%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 26/27 (26 robust) | -3.62% (DD 13.6%) | `ema=250, ent=30, ext=10` | +16.98% / 12.2% / 1.26 | -9.05% / 14.7% / 0.69 / $-90.84 | **CAUTION (DEFENSIVE_ONLY)** |
| `keltner_breakout` | 30/36 (30 robust) | -9.97% (DD 16.9%) | `t_ema=200, c_ema=20, up=2.5, ex=1.0` | +16.75% / 13.4% / 1.33 | -7.86% / 13.9% / 0.66 / $-79.26 | **CAUTION (DEFENSIVE_ONLY)** |
| `supertrend_rsi` | 54/72 (54 robust) | -0.64% (DD 11.5%) | `t_ema=150, st=20x4.0, rsi=45-80` | +6.54% / 12.0% / 1.14 | -5.89% / 10.1% / 0.67 / $-63.72 | **CAUTION (DEFENSIVE_ONLY)** |
| `dual_ema_adx` | 36/54 (36 robust) | -6.13% (DD 8.1%) | `t_ema=200, ema=15/65, adx>=20` | +11.10% / 12.6% / 1.30 | -1.81% / 8.9% / 0.87 / $-42.01 | **CAUTION (DEFENSIVE_ONLY)** |
| `ichimoku` | 2/24 (0 robust) | -2.84% (DD 8.1%) | `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -2.80% / 17.4% / 0.91 | +0.66% / 8.6% / 1.05 / $-25.11 | **FAIL (NO_ROBUST_PLATEAU)** |
| `custom` | 54/54 (52 robust) | +0.62% (DD 5.2%) | `t_ema=150, st=4.0, adx>=21, trail=4.5` | +19.13% / 7.7% / 2.43 | -1.21% / 6.2% / 0.86 / $-31.27 | **CAUTION (DEFENSIVE_ONLY)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 26 profitable on Train, 26 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +20.77% (13.2%, PF 1.32, 140t) | -3.62% (13.6%, PF 0.86, 64t, $-74.64) | BASELINE |
| `ema=250, ent=30, ext=10` | 1.12 | 100% (6) | +16.98% (12.2%, PF 1.26, 137t) | -9.05% (14.7%, PF 0.69, 67t, $-90.84) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=30, ext=15` | 1.09 | 100% (5) | +17.95% (12.6%, PF 1.30, 122t) | -5.91% (13.3%, PF 0.79, 61t, $-87.31) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=20, ext=15` | 1.06 | 100% (4) | +16.19% (14.9%, PF 1.23, 133t) | -3.79% (14.3%, PF 0.86, 62t, $-78.44) | CAUTION (DEFENSIVE_ONLY) |

### `keltner_breakout` (Grid: 36 variants, 30 profitable on Train, 30 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +10.62% (16.6%, PF 1.16, 148t) | -9.97% (16.9%, PF 0.64, 66t, $-93.01) | BASELINE |
| `t_ema=200, c_ema=20, up=2.5, ex=1.0` | 0.97 | 100% (5) | +16.75% (13.4%, PF 1.33, 106t) | -7.86% (13.9%, PF 0.66, 46t, $-79.26) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=1.5, ex=1.0` | 0.96 | 100% (5) | +20.09% (13.3%, PF 1.30, 136t) | -7.87% (14.7%, PF 0.73, 65t, $-89.84) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=2.0, ex=1.0` | 0.95 | 100% (6) | +18.32% (13.2%, PF 1.31, 124t) | -8.77% (15.7%, PF 0.67, 59t, $-87.01) | CAUTION (DEFENSIVE_ONLY) |

### `supertrend_rsi` (Grid: 72 variants, 54 profitable on Train, 54 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +1.81% (14.7%, PF 1.02, 88t) | -0.64% (11.5%, PF 0.96, 34t, $-58.63) | BASELINE |
| `t_ema=150, st=20x4.0, rsi=45-80` | 0.35 | 100% (6) | +6.54% (12.0%, PF 1.14, 80t) | -5.89% (10.1%, PF 0.67, 38t, $-63.72) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=150, st=20x4.0, rsi=50-80` | 0.35 | 100% (6) | +6.54% (12.0%, PF 1.14, 80t) | -5.89% (10.1%, PF 0.67, 38t, $-63.72) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=150, st=20x4.0, rsi=45-75` | 0.33 | 100% (6) | +6.45% (11.3%, PF 1.15, 79t) | -5.76% (10.0%, PF 0.68, 35t, $-65.22) | CAUTION (DEFENSIVE_ONLY) |

### `dual_ema_adx` (Grid: 54 variants, 36 profitable on Train, 36 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +3.90% (9.2%, PF 1.12, 55t) | -6.13% (8.1%, PF 0.51, 26t, $-43.53) | BASELINE |
| `t_ema=200, ema=15/65, adx>=20` | 0.61 | 100% (5) | +11.10% (12.6%, PF 1.30, 75t) | -1.81% (8.9%, PF 0.87, 34t, $-42.01) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=15/65, adx>=25` | 0.55 | 83% (6) | +6.25% (7.8%, PF 1.23, 55t) | -6.33% (8.1%, PF 0.50, 26t, $-44.32) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=25/65, adx>=25` | 0.53 | 83% (6) | +5.80% (7.8%, PF 1.22, 54t) | -5.88% (8.0%, PF 0.53, 26t, $-43.09) | CAUTION (DEFENSIVE_ONLY) |

### `ichimoku` (Grid: 24 variants, 2 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -3.13% (17.4%, PF 0.90, 143t) | -2.84% (8.1%, PF 0.84, 70t, $-39.52) | BASELINE |
| `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -0.15 | 20% (5) | -2.80% (17.4%, PF 0.91, 126t) | +0.66% (8.6%, PF 1.05, 41t, $-25.11) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `crypto_15_45_90_30, fk=0, ch=1, ex=kumo_break` | -0.17 | 33% (6) | +2.79% (16.7%, PF 1.01, 137t) | +7.15% (8.7%, PF 1.52, 42t, $-24.31) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%) |
| `crypto_15_45_90_30, fk=1, ch=1, ex=kumo_break` | -0.17 | 17% (6) | -0.11% (19.9%, PF 0.96, 127t) | -0.80% (9.3%, PF 0.94, 40t, $-30.72) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

### `custom` (Grid: 54 variants, 54 profitable on Train, 52 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +15.97% (9.7%, PF 1.86, 36t) | +0.62% (5.2%, PF 1.10, 15t, $-21.61) | BASELINE |
| `t_ema=150, st=4.0, adx>=21, trail=4.5` | 2.42 | 100% (6) | +19.13% (7.7%, PF 2.43, 25t) | -1.21% (6.2%, PF 0.86, 15t, $-31.27) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, st=4.0, adx>=21, trail=4.0` | 2.36 | 100% (5) | +17.44% (7.0%, PF 2.41, 28t) | +3.28% (4.5%, PF 1.70, 12t, $-15.76) | PASS |
| `t_ema=150, st=4.0, adx>=21, trail=5.0` | 2.22 | 100% (5) | +15.47% (7.5%, PF 2.07, 26t) | -1.22% (6.3%, PF 0.85, 15t, $-30.79) | CAUTION (DEFENSIVE_ONLY) |

## 3. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)

### `donchian_ema` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.donchian_ema]
ema_period = 250
donchian_entry_lookback = 30
donchian_exit_lookback = 10
```

### `keltner_breakout` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.keltner_breakout]
trend_ema_period = 200
channel_ema_period = 20
channel_atr_period = 14
upper_atr_multiplier = "2.5"
exit_atr_multiplier = "1.0"
```

### `supertrend_rsi` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.supertrend_rsi]
trend_ema_period = 150
st_atr_period = 20
st_multiplier = "4.0"
rsi_period = 14
rsi_min = "45"
rsi_max = "80"
require_fresh_flip = true
```

### `dual_ema_adx` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.dual_ema_adx]
trend_ema_period = 200
fast_ema_period = 15
slow_ema_period = 65
adx_period = 14
adx_threshold = "20"
require_fresh_signal = true
```

### `custom` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.custom]
trend_ema_period = 150
st_atr_period = 14
st_multiplier = "4.0"
rsi_period = 14
rsi_min = "45"
rsi_max = "80"
adx_period = 14
adx_min = "21"
require_di_bullish = true
require_fresh_flip = true
trail_atr_multiplier = "4.5"
```

