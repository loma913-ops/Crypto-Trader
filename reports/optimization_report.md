# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-10 16:49 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2025-02-04` to `2026-05-21` (11308 bars) | Equal-Weight B&H: `-40.17%` (MaxDD `61.20%`)
- **Untouched Holdout Window (30%):** `2026-05-21` to `2026-12-09` (4847 bars) | Equal-Weight B&H: `-28.98%` (MaxDD `53.73%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, `min_holdout_trades >= 20`, `min_holdout_sharpe >= 0.50`, `max_bootstrap_p_value <= 0.10`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / Sharpe / p-val / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 0/27 (0 robust) | -24.94% (DD 31.3%) | `ema=250, ent=20, ext=15` | -45.06% / 47.7% / 0.50 | -20.62% / 24.2% / 0.51 / -1.32 / 0.890 / $-145.80 | **FAIL (NO_ROBUST_PLATEAU)** |
| `keltner_breakout` | 0/36 (0 robust) | -26.06% (DD 33.1%) | `t_ema=150, c_ema=20, up=1.5, ex=1.0` | -41.72% / 48.4% / 0.60 | -25.81% / 26.4% / 0.46 / -1.63 / 0.970 / $-164.98 | **FAIL (NO_ROBUST_PLATEAU)** |
| `supertrend_rsi` | 0/72 (0 robust) | -5.92% (DD 21.0%) | `t_ema=200, st=10x4.0, rsi=45-80` | -16.66% / 27.5% / 0.69 | -10.65% / 17.9% / 0.60 / -0.78 / 0.871 / $-103.90 | **FAIL (NO_ROBUST_PLATEAU)** |
| `dual_ema_adx` | 0/54 (0 robust) | -9.51% (DD 15.7%) | `t_ema=150, ema=15/45, adx>=30` | -10.55% / 23.8% / 0.56 | -0.02% / 7.4% / 1.00 / 0.08 / 0.466 / $-24.97 | **FAIL (NO_ROBUST_PLATEAU)** |
| `ichimoku` | 0/24 (0 robust) | -10.71% (DD 19.2%) | `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -36.46% / 45.3% / 0.53 | +2.29% / 11.6% / 1.15 / 0.29 / 0.334 / $-38.52 | **FAIL (NO_ROBUST_PLATEAU)** |
| `custom` | 69/81 (13 robust) | +2.50% (DD 9.9%) | `t_ema=200, st=4.5, adx>=21, trail=4.5` | +11.28% / 12.8% / 1.65 | +0.57% / 11.4% / 1.06 / 0.14 / 0.483 / $-37.49 | **CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE)** |
| `parabolic_sar` | 0/16 (0 robust) | -30.77% (DD 33.4%) | `t_ema=200, af=0.02/0.01/0.15` | -41.59% / 47.4% / 0.48 | -25.85% / 28.7% / 0.45 / -1.96 / 0.976 / $-163.38 | **FAIL (NO_ROBUST_PLATEAU)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -44.64% (44.6%, PF 0.52, 126t) | -24.94% (31.3%, PF 0.45, S -1.72, p=0.960, 56t, $-164.24) | BASELINE |
| `ema=250, ent=20, ext=15` | -1.27 | 0% (4) | -45.06% (47.7%, PF 0.50, 120t) | -20.62% (24.2%, PF 0.51, S -1.32, p=0.890, 49t, $-145.80) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `ema=250, ent=30, ext=15` | -1.27 | 0% (5) | -38.98% (41.5%, PF 0.54, 108t) | -23.95% (27.2%, PF 0.45, S -1.62, p=0.918, 49t, $-158.93) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `ema=250, ent=40, ext=15` | -1.27 | 0% (4) | -39.03% (41.6%, PF 0.52, 104t) | -24.99% (29.8%, PF 0.44, S -1.79, p=0.929, 48t, $-164.55) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `keltner_breakout` (Grid: 36 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -50.54% (50.5%, PF 0.48, 139t) | -26.06% (33.1%, PF 0.46, S -1.78, p=0.962, 57t, $-173.38) | BASELINE |
| `t_ema=150, c_ema=20, up=1.5, ex=1.0` | -1.22 | 0% (5) | -41.72% (48.4%, PF 0.60, 136t) | -25.81% (26.4%, PF 0.46, S -1.63, p=0.970, 58t, $-164.98) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, c_ema=20, up=1.5, ex=1.0` | -1.23 | 0% (5) | -41.40% (44.8%, PF 0.56, 124t) | -21.57% (27.4%, PF 0.53, S -1.31, p=0.921, 54t, $-152.16) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=150, c_ema=30, up=1.5, ex=1.0` | -1.24 | 0% (5) | -45.78% (50.0%, PF 0.55, 136t) | -30.49% (30.6%, PF 0.41, S -2.07, p=0.970, 60t, $-182.74) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `supertrend_rsi` (Grid: 72 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -35.65% (43.4%, PF 0.50, 77t) | -5.92% (21.0%, PF 0.78, S -0.33, p=0.606, 25t, $-103.29) | BASELINE |
| `t_ema=200, st=10x4.0, rsi=45-80` | -0.88 | 0% (6) | -16.66% (27.5%, PF 0.69, 67t) | -10.65% (17.9%, PF 0.60, S -0.78, p=0.871, 30t, $-103.90) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=200, st=10x4.0, rsi=50-80` | -0.88 | 0% (6) | -16.66% (27.5%, PF 0.69, 67t) | -10.65% (17.9%, PF 0.60, S -0.78, p=0.871, 30t, $-103.90) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=200, st=10x4.0, rsi=45-75` | -0.88 | 0% (6) | -16.66% (27.5%, PF 0.69, 67t) | -11.77% (19.0%, PF 0.57, S -0.91, p=0.878, 29t, $-108.26) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

### `dual_ema_adx` (Grid: 54 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -19.56% (27.0%, PF 0.48, 52t) | -9.51% (15.7%, PF 0.50, S -0.89, p=0.853, 17t, $-74.68) | BASELINE |
| `t_ema=150, ema=15/45, adx>=30` | -0.86 | 0% (5) | -10.55% (23.8%, PF 0.56, 34t) | -0.02% (7.4%, PF 1.00, S 0.08, p=0.466, 9t, $-24.97) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=200, ema=15/45, adx>=30` | -0.86 | 0% (5) | -10.55% (23.8%, PF 0.56, 34t) | -0.02% (7.4%, PF 1.00, S 0.08, p=0.466, 9t, $-24.97) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=150, ema=15/55, adx>=30` | -0.87 | 0% (6) | -11.87% (24.2%, PF 0.52, 34t) | -0.02% (7.4%, PF 1.00, S 0.08, p=0.466, 9t, $-24.97) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

### `ichimoku` (Grid: 24 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -46.26% (50.4%, PF 0.45, 133t) | -10.71% (19.2%, PF 0.63, S -0.68, p=0.851, 49t, $-90.52) | BASELINE |
| `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -1.22 | 0% (5) | -36.46% (45.3%, PF 0.53, 97t) | +2.29% (11.6%, PF 1.15, S 0.29, p=0.334, 27t, $-38.52) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=1, ch=0, ex=kumo_break` | -1.26 | 0% (5) | -38.33% (46.9%, PF 0.51, 104t) | -0.35% (12.7%, PF 0.98, S 0.10, p=0.457, 32t, $-48.11) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -1.26 | 0% (5) | -40.24% (45.9%, PF 0.51, 110t) | -5.39% (13.8%, PF 0.74, S -0.29, p=0.669, 32t, $-67.19) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `custom` (Grid: 81 variants, 69 profitable on Train, 13 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +11.29% (14.1%, PF 1.74, 21t) | +2.50% (9.9%, PF 1.35, S 0.38, p=0.396, 7t, $-28.62) | BASELINE |
| `t_ema=200, st=4.5, adx>=21, trail=4.5` | 1.10 | 100% (6) | +11.28% (12.8%, PF 1.65, 27t) | +0.57% (11.4%, PF 1.06, S 0.14, p=0.483, 8t, $-37.49) | CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE) (ho_trades<20, ho_sharpe<0.50, ho_p>0.10) |
| `t_ema=200, st=4.5, adx>=21, trail=5.0` | 0.99 | 100% (7) | +8.59% (14.2%, PF 1.47, 27t) | +0.16% (11.6%, PF 1.02, S 0.09, p=0.503, 8t, $-38.51) | CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE) (ho_trades<20, ho_sharpe<0.50, ho_p>0.10) |
| `t_ema=200, st=5.0, adx>=21, trail=4.5` | 0.99 | 100% (5) | +6.10% (15.1%, PF 1.29, 26t) | +7.26% (6.5%, PF 3.00, S 1.14, p=0.169, 5t, $-14.51) | CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE) (ho_trades<20, ho_p>0.10) |

### `parabolic_sar` (Grid: 16 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -57.76% (58.0%, PF 0.41, 160t) | -30.77% (33.4%, PF 0.39, S -2.55, p=0.993, 65t, $-181.33) | BASELINE |
| `t_ema=200, af=0.02/0.01/0.15` | -1.32 | 0% (5) | -41.59% (47.4%, PF 0.48, 120t) | -25.85% (28.7%, PF 0.45, S -1.96, p=0.976, 54t, $-163.38) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, af=0.02/0.01/0.20` | -1.32 | 0% (5) | -41.67% (47.4%, PF 0.48, 120t) | -25.32% (28.2%, PF 0.45, S -1.91, p=0.978, 54t, $-161.27) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, af=0.01/0.01/0.15` | -1.36 | 0% (5) | -48.22% (50.9%, PF 0.40, 113t) | -20.55% (23.5%, PF 0.48, S -1.59, p=0.937, 45t, $-137.47) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

## 3. Strategy-Agnostic Walk-Forward Summary (Rolling, 180d Train -> 90d Test, Min Train Trades=8)

| Strategy | Folds | Positive Folds | Compounded Blind OOS | Avg OOS Sharpe | Worst Fold MaxDD | Fallbacks | WF Gate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 5 | 0/5 (0%) | -48.82% | -2.02 | 31.31% | 5 | **CAUTION** |
| `keltner_breakout` | 5 | 0/5 (0%) | -50.44% | -2.20 | 28.73% | 5 | **CAUTION** |
| `supertrend_rsi` | 5 | 0/5 (0%) | -31.27% | -1.59 | 21.01% | 3 | **CAUTION** |
| `dual_ema_adx` | 5 | 0/5 (0%) | -26.89% | -2.24 | 15.74% | 3 | **CAUTION** |
| `ichimoku` | 5 | 0/5 (0%) | -57.03% | -2.77 | 29.41% | 4 | **CAUTION** |
| `custom` | 5 | 2/5 (40%) | -4.15% | -0.19 | 11.61% | 3 | **CAUTION** |
| `parabolic_sar` | 5 | 0/5 (0%) | -56.50% | -3.10 | 32.64% | 5 | **CAUTION** |

## 4. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)

### `custom` (CAUTION (LOW_SAMPLE_OR_SIGNIFICANCE))

```toml
[strategy.custom]
trend_ema_period = 200
st_atr_period = 14
st_multiplier = "4.5"
rsi_period = 14
rsi_min = "45"
rsi_max = "80"
adx_period = 14
adx_min = "21"
require_di_bullish = true
require_fresh_flip = true
trail_atr_multiplier = "4.5"
trail_step1_r = "3.5"
trail_step1_atr_multiplier = "3.5"
trail_step2_r = "6.0"
trail_step2_atr_multiplier = "2.5"
```

