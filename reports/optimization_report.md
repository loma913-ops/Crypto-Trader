# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-09 15:17 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2024-09-20` to `2026-04-10` (13600 bars) | Equal-Weight B&H: `-14.74%` (MaxDD `61.23%`)
- **Untouched Holdout Window (30%):** `2026-04-10` to `2026-12-09` (5829 bars) | Equal-Weight B&H: `-29.44%` (MaxDD `53.50%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, `min_holdout_trades >= 20`, `min_holdout_sharpe >= 0.50`, `max_bootstrap_p_value <= 0.10`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / Sharpe / p-val / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 26/27 (26 robust) | -4.09% (DD 13.6%) | `ema=250, ent=30, ext=15` | +16.87% / 12.4% / 1.33 | -6.87% / 14.9% / 0.77 / -0.45 / 0.771 / $-90.49 | **CAUTION (DEFENSIVE_ONLY)** |
| `keltner_breakout` | 30/36 (30 robust) | -11.69% (DD 16.9%) | `t_ema=200, c_ema=20, up=2.5, ex=1.0` | +17.72% / 13.4% / 1.38 | -8.95% / 13.9% / 0.64 / -0.80 / 0.904 / $-83.04 | **CAUTION (DEFENSIVE_ONLY)** |
| `supertrend_rsi` | 56/72 (56 robust) | -0.95% (DD 11.5%) | `t_ema=150, st=20x4.0, rsi=45-80` | +9.65% / 12.0% / 1.22 | -6.57% / 12.3% / 0.66 / -0.71 / 0.749 / $-66.15 | **CAUTION (DEFENSIVE_ONLY)** |
| `dual_ema_adx` | 36/54 (36 robust) | -7.13% (DD 9.7%) | `t_ema=200, ema=15/65, adx>=20` | +14.57% / 12.6% / 1.41 | -2.28% / 8.9% / 0.85 / -0.19 / 0.596 / $-43.71 | **CAUTION (DEFENSIVE_ONLY)** |
| `ichimoku` | 2/24 (0 robust) | -1.47% (DD 9.1%) | `crypto_15_45_90_30, fk=1, ch=1, ex=kumo_break` | +0.81% / 19.9% / 1.02 | -1.05% / 9.3% / 0.93 / -0.03 / 0.546 / $-31.66 | **FAIL (NO_ROBUST_PLATEAU)** |
| `custom` | 31/54 (31 robust) | +2.87% (DD 5.1%) | `t_ema=200, st=4.0, adx>=21, trail=4.5` | +23.05% / 6.3% / 2.49 | +2.87% / 5.1% / 1.44 / 0.58 / 0.430 / $-23.51 | **CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE)** |
| `parabolic_sar` | 8/16 (8 robust) | -18.95% (DD 19.3%) | `t_ema=200, af=0.02/0.01/0.20` | +9.67% / 10.6% / 1.18 | -8.25% / 14.4% / 0.73 / -0.64 / 0.781 / $-86.69 | **CAUTION (DEFENSIVE_ONLY)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 26 profitable on Train, 26 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +17.73% (13.2%, PF 1.29, 148t) | -4.09% (13.6%, PF 0.86, S -0.23, p=0.711, 70t, $-76.23) | BASELINE |
| `ema=250, ent=30, ext=15` | 0.99 | 100% (5) | +16.87% (12.4%, PF 1.33, 128t) | -6.87% (14.9%, PF 0.77, S -0.45, p=0.771, 67t, $-90.49) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=30, ext=10` | 0.96 | 100% (6) | +14.62% (12.2%, PF 1.26, 145t) | -9.61% (14.7%, PF 0.69, S -0.70, p=0.902, 73t, $-92.72) | CAUTION (DEFENSIVE_ONLY) |
| `ema=200, ent=30, ext=15` | 0.93 | 100% (6) | +18.33% (12.0%, PF 1.33, 133t) | -2.74% (12.6%, PF 0.90, S -0.11, p=0.649, 65t, $-75.93) | CAUTION (DEFENSIVE_ONLY) |

### `keltner_breakout` (Grid: 36 variants, 30 profitable on Train, 30 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +12.07% (16.6%, PF 1.20, 154t) | -11.69% (16.9%, PF 0.62, S -1.02, p=0.913, 73t, $-98.86) | BASELINE |
| `t_ema=200, c_ema=20, up=2.5, ex=1.0` | 1.03 | 100% (5) | +17.72% (13.4%, PF 1.38, 112t) | -8.95% (13.9%, PF 0.64, S -0.80, p=0.904, 50t, $-83.04) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=2.0, ex=1.0` | 0.98 | 100% (6) | +18.86% (13.2%, PF 1.35, 131t) | -10.36% (15.7%, PF 0.64, S -0.86, p=0.893, 65t, $-92.47) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=1.5, ex=1.0` | 0.93 | 100% (5) | +18.80% (13.3%, PF 1.31, 144t) | -8.16% (15.6%, PF 0.74, S -0.55, p=0.826, 71t, $-90.79) | CAUTION (DEFENSIVE_ONLY) |

### `supertrend_rsi` (Grid: 72 variants, 56 profitable on Train, 56 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +2.18% (14.1%, PF 1.05, 95t) | -0.95% (11.5%, PF 0.95, S 0.00, p=0.619, 37t, $-59.66) | BASELINE |
| `t_ema=150, st=20x4.0, rsi=45-80` | 0.55 | 100% (6) | +9.65% (12.0%, PF 1.22, 83t) | -6.57% (12.3%, PF 0.66, S -0.71, p=0.749, 42t, $-66.15) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=150, st=20x4.0, rsi=50-80` | 0.55 | 100% (6) | +9.65% (12.0%, PF 1.22, 83t) | -6.57% (12.3%, PF 0.66, S -0.71, p=0.749, 42t, $-66.15) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=150, st=20x4.0, rsi=45-75` | 0.54 | 100% (6) | +9.56% (11.3%, PF 1.23, 82t) | -6.44% (11.6%, PF 0.67, S -0.74, p=0.729, 39t, $-67.63) | CAUTION (DEFENSIVE_ONLY) |

### `dual_ema_adx` (Grid: 54 variants, 36 profitable on Train, 36 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +4.95% (9.1%, PF 1.21, 59t) | -7.13% (9.7%, PF 0.49, S -0.99, p=0.921, 32t, $-47.31) | BASELINE |
| `t_ema=200, ema=15/65, adx>=20` | 0.85 | 100% (5) | +14.57% (12.6%, PF 1.41, 78t) | -2.28% (8.9%, PF 0.85, S -0.19, p=0.596, 38t, $-43.71) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=20/65, adx>=20` | 0.81 | 100% (6) | +8.70% (13.3%, PF 1.26, 78t) | -2.57% (9.3%, PF 0.84, S -0.21, p=0.586, 38t, $-44.05) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=25/65, adx>=25` | 0.78 | 83% (6) | +6.27% (7.8%, PF 1.30, 57t) | -6.82% (9.5%, PF 0.51, S -0.95, p=0.913, 32t, $-46.63) | CAUTION (DEFENSIVE_ONLY) |

### `ichimoku` (Grid: 24 variants, 2 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -3.87% (17.3%, PF 0.92, 148t) | -1.47% (9.1%, PF 0.91, S -0.08, p=0.549, 73t, $-34.46) | BASELINE |
| `crypto_15_45_90_30, fk=1, ch=1, ex=kumo_break` | -0.09 | 33% (6) | +0.81% (19.9%, PF 1.02, 128t) | -1.05% (9.3%, PF 0.93, S -0.03, p=0.546, 47t, $-31.66) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%) |
| `crypto_15_45_90_30, fk=0, ch=1, ex=kumo_break` | -0.09 | 33% (6) | +4.17% (16.7%, PF 1.03, 139t) | +6.87% (8.7%, PF 1.45, S 0.63, p=0.241, 49t, $-25.26) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%) |
| `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -0.12 | 20% (5) | -2.54% (17.1%, PF 0.95, 129t) | +0.22% (8.6%, PF 1.01, S 0.10, p=0.487, 48t, $-26.76) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

### `custom` (Grid: 54 variants, 31 profitable on Train, 31 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +23.05% (6.3%, PF 2.49, 34t) | +2.87% (5.1%, PF 1.44, S 0.58, p=0.430, 15t, $-23.51) | BASELINE |
| `t_ema=200, st=4.0, adx>=21, trail=4.5` | 2.90 | 100% (6) | +23.05% (6.3%, PF 2.49, 34t) | +2.87% (5.1%, PF 1.44, S 0.58, p=0.430, 15t, $-23.51) | CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE) (ho_trades<20, ho_p>0.10) |
| `t_ema=200, st=4.0, adx>=21, trail=4.0` | 2.79 | 100% (5) | +17.74% (4.9%, PF 2.35, 34t) | +3.11% (4.9%, PF 1.48, S 0.61, p=0.382, 15t, $-22.64) | CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE) (ho_trades<20, ho_p>0.10) |
| `t_ema=200, st=4.0, adx>=21, trail=5.0` | 2.71 | 100% (5) | +21.63% (5.9%, PF 2.39, 33t) | +3.02% (5.1%, PF 1.48, S 0.61, p=0.427, 15t, $-22.94) | CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE) (ho_trades<20, ho_p>0.10) |

### `parabolic_sar` (Grid: 16 variants, 8 profitable on Train, 8 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +7.29% (13.5%, PF 1.10, 207t) | -18.95% (19.3%, PF 0.49, S -1.93, p=0.981, 93t, $-119.72) | BASELINE |
| `t_ema=200, af=0.02/0.01/0.20` | 0.50 | 100% (5) | +9.67% (10.6%, PF 1.18, 168t) | -8.25% (14.4%, PF 0.73, S -0.64, p=0.781, 73t, $-86.69) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, af=0.02/0.01/0.15` | 0.49 | 100% (5) | +10.60% (10.2%, PF 1.20, 167t) | -8.25% (14.4%, PF 0.73, S -0.64, p=0.781, 73t, $-86.69) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, af=0.02/0.02/0.15` | 0.26 | 60% (5) | +6.94% (12.9%, PF 1.11, 197t) | -17.96% (18.3%, PF 0.50, S -1.82, p=0.972, 91t, $-115.76) | CAUTION (DEFENSIVE_ONLY) |

## 3. Strategy-Agnostic Walk-Forward Summary (Rolling, 180d Train -> 90d Test, Min Train Trades=8)

| Strategy | Folds | Positive Folds | Compounded Blind OOS | Avg OOS Sharpe | Worst Fold MaxDD | Fallbacks | WF Gate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 6 | 2/6 (33%) | +9.93% | 0.11 | 8.86% | 3 | **CAUTION** |
| `keltner_breakout` | 6 | 2/6 (33%) | -7.76% | -0.78 | 11.57% | 3 | **CAUTION** |
| `supertrend_rsi` | 6 | 2/6 (33%) | -4.77% | -1.08 | 9.72% | 3 | **CAUTION** |
| `dual_ema_adx` | 6 | 2/6 (33%) | -3.51% | -0.73 | 7.08% | 2 | **CAUTION** |
| `ichimoku` | 6 | 3/6 (50%) | -8.35% | -0.65 | 10.84% | 3 | **CAUTION** |
| `custom` | 6 | 4/6 (67%) | +7.19% | 0.62 | 4.66% | 1 | **PASS** |
| `parabolic_sar` | 6 | 3/6 (50%) | -5.53% | -0.74 | 9.97% | 3 | **CAUTION** |

## 4. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)

### `donchian_ema` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.donchian_ema]
ema_period = 250
donchian_entry_lookback = 30
donchian_exit_lookback = 15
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

### `custom` (CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE))

```toml
[strategy.custom]
trend_ema_period = 200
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
trail_step1_r = "2.5"
trail_step1_atr_multiplier = "3.0"
trail_step2_r = "4.0"
trail_step2_atr_multiplier = "2.0"
```

### `parabolic_sar` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.parabolic_sar]
trend_ema_period = 200
af_start = "0.02"
af_step = "0.01"
af_max = "0.20"
require_fresh_flip = true
use_sar_as_trailing_stop = true
```

