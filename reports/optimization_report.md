# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-10 16:16 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2025-01-27` to `2026-05-19` (11448 bars) | Equal-Weight B&H: `-43.38%` (MaxDD `60.87%`)
- **Untouched Holdout Window (30%):** `2026-05-19` to `2026-12-09` (4907 bars) | Equal-Weight B&H: `-28.58%` (MaxDD `53.73%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, `min_holdout_trades >= 20`, `min_holdout_sharpe >= 0.50`, `max_bootstrap_p_value <= 0.10`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / Sharpe / p-val / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 0/27 (0 robust) | -24.94% (DD 31.3%) | `ema=200, ent=20, ext=10` | -48.20% / 48.8% / 0.51 | -24.22% / 31.0% / 0.47 / -1.61 / 0.958 / $-161.68 | **FAIL (NO_ROBUST_PLATEAU)** |
| `keltner_breakout` | 0/36 (0 robust) | -26.06% (DD 33.1%) | `t_ema=200, c_ema=20, up=1.5, ex=1.0` | -44.96% / 45.0% / 0.52 | -21.57% / 27.4% / 0.53 / -1.31 / 0.921 / $-152.16 | **FAIL (NO_ROBUST_PLATEAU)** |
| `supertrend_rsi` | 0/72 (0 robust) | -5.92% (DD 21.0%) | `t_ema=200, st=10x4.0, rsi=45-80` | -19.70% / 27.5% / 0.64 | -10.65% / 17.9% / 0.60 / -0.77 / 0.871 / $-103.90 | **FAIL (NO_ROBUST_PLATEAU)** |
| `dual_ema_adx` | 0/54 (0 robust) | -9.51% (DD 15.7%) | `t_ema=150, ema=15/45, adx>=30` | -10.55% / 23.8% / 0.56 | -0.02% / 7.4% / 1.00 / 0.08 / 0.466 / $-24.97 | **FAIL (NO_ROBUST_PLATEAU)** |
| `ichimoku` | 0/24 (0 robust) | -10.71% (DD 19.2%) | `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -39.42% / 45.3% / 0.50 | +2.29% / 11.6% / 1.15 / 0.29 / 0.334 / $-38.52 | **FAIL (NO_ROBUST_PLATEAU)** |
| `custom` | 4/54 (2 robust) | -5.94% (DD 11.6%) | `t_ema=200, st=4.0, adx>=21, trail=4.5` | +5.63% / 16.9% / 1.18 | -5.94% / 11.6% / 0.63 / -0.66 / 0.770 / $-63.64 | **CAUTION (DEFENSIVE_ONLY)** |
| `parabolic_sar` | 0/16 (0 robust) | -31.73% (DD 33.4%) | `t_ema=200, af=0.02/0.01/0.15` | -43.92% / 47.4% / 0.45 | -25.85% / 28.7% / 0.45 / -1.96 / 0.976 / $-163.38 | **FAIL (NO_ROBUST_PLATEAU)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -48.26% (48.5%, PF 0.48, 130t) | -24.94% (31.3%, PF 0.45, S -1.71, p=0.960, 56t, $-164.24) | BASELINE |
| `ema=200, ent=20, ext=10` | -1.33 | 0% (6) | -48.20% (48.8%, PF 0.51, 139t) | -24.22% (31.0%, PF 0.47, S -1.61, p=0.958, 58t, $-161.68) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `ema=250, ent=20, ext=15` | -1.33 | 0% (4) | -47.75% (48.3%, PF 0.47, 124t) | -20.62% (24.2%, PF 0.51, S -1.31, p=0.890, 49t, $-145.80) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `ema=200, ent=20, ext=15` | -1.33 | 0% (5) | -47.77% (48.4%, PF 0.50, 130t) | -17.98% (23.8%, PF 0.55, S -1.10, p=0.861, 50t, $-137.00) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `keltner_breakout` (Grid: 36 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -53.34% (53.5%, PF 0.45, 143t) | -26.06% (33.1%, PF 0.46, S -1.77, p=0.962, 57t, $-173.38) | BASELINE |
| `t_ema=200, c_ema=20, up=1.5, ex=1.0` | -1.29 | 0% (5) | -44.96% (45.0%, PF 0.52, 129t) | -21.57% (27.4%, PF 0.53, S -1.31, p=0.921, 54t, $-152.16) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=150, c_ema=20, up=1.5, ex=1.0` | -1.29 | 0% (5) | -44.64% (48.4%, PF 0.57, 140t) | -25.81% (26.4%, PF 0.46, S -1.62, p=0.970, 58t, $-164.98) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=150, c_ema=30, up=1.5, ex=1.0` | -1.29 | 0% (5) | -48.27% (50.0%, PF 0.52, 140t) | -30.49% (30.6%, PF 0.41, S -2.06, p=0.970, 60t, $-182.74) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `supertrend_rsi` (Grid: 72 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -39.41% (43.4%, PF 0.46, 80t) | -5.92% (21.0%, PF 0.78, S -0.32, p=0.606, 25t, $-103.29) | BASELINE |
| `t_ema=200, st=10x4.0, rsi=45-80` | -1.02 | 0% (6) | -19.70% (27.5%, PF 0.64, 69t) | -10.65% (17.9%, PF 0.60, S -0.77, p=0.871, 30t, $-103.90) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=200, st=10x4.0, rsi=50-80` | -1.02 | 0% (6) | -19.70% (27.5%, PF 0.64, 69t) | -10.65% (17.9%, PF 0.60, S -0.77, p=0.871, 30t, $-103.90) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=200, st=10x4.0, rsi=45-75` | -1.02 | 0% (6) | -19.70% (27.5%, PF 0.64, 69t) | -11.77% (19.0%, PF 0.57, S -0.90, p=0.878, 29t, $-108.26) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

### `dual_ema_adx` (Grid: 54 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -19.56% (27.0%, PF 0.48, 52t) | -9.51% (15.7%, PF 0.50, S -0.89, p=0.853, 17t, $-74.68) | BASELINE |
| `t_ema=150, ema=15/45, adx>=30` | -0.86 | 0% (5) | -10.55% (23.8%, PF 0.56, 34t) | -0.02% (7.4%, PF 1.00, S 0.08, p=0.466, 9t, $-24.97) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=200, ema=15/45, adx>=30` | -0.86 | 0% (5) | -10.55% (23.8%, PF 0.56, 34t) | -0.02% (7.4%, PF 1.00, S 0.08, p=0.466, 9t, $-24.97) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `t_ema=150, ema=15/55, adx>=30` | -0.86 | 0% (6) | -11.87% (24.2%, PF 0.52, 34t) | -0.02% (7.4%, PF 1.00, S 0.08, p=0.466, 9t, $-24.97) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

### `ichimoku` (Grid: 24 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -48.63% (50.4%, PF 0.43, 135t) | -10.71% (19.2%, PF 0.63, S -0.68, p=0.851, 49t, $-90.52) | BASELINE |
| `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -1.28 | 0% (5) | -39.42% (45.3%, PF 0.50, 99t) | +2.29% (11.6%, PF 1.15, S 0.29, p=0.334, 27t, $-38.52) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=1, ch=0, ex=kumo_break` | -1.31 | 0% (5) | -41.20% (46.9%, PF 0.48, 106t) | -0.35% (12.7%, PF 0.98, S 0.10, p=0.457, 32t, $-48.11) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -1.32 | 0% (5) | -43.03% (45.9%, PF 0.48, 112t) | -5.39% (13.8%, PF 0.74, S -0.29, p=0.669, 32t, $-67.19) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `custom` (Grid: 54 variants, 4 profitable on Train, 2 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +5.63% (16.9%, PF 1.18, 32t) | -5.94% (11.6%, PF 0.63, S -0.66, p=0.770, 12t, $-63.64) | BASELINE |
| `t_ema=200, st=4.0, adx>=21, trail=4.5` | -0.03 | 50% (6) | +5.63% (16.9%, PF 1.18, 32t) | -5.94% (11.6%, PF 0.63, S -0.66, p=0.770, 12t, $-63.64) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, st=4.0, adx>=21, trail=4.0` | -0.23 | 60% (5) | +0.90% (15.8%, PF 1.03, 32t) | -7.30% (12.6%, PF 0.57, S -0.87, p=0.822, 13t, $-67.92) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, st=4.0, adx>=21, trail=5.0` | -0.03 | 40% (5) | +7.32% (16.7%, PF 1.24, 32t) | -6.12% (11.6%, PF 0.62, S -0.69, p=0.776, 12t, $-64.61) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%) |

### `parabolic_sar` (Grid: 16 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Sharpe, p-val, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -58.36% (59.3%, PF 0.40, 163t) | -31.73% (33.4%, PF 0.38, S -2.63, p=0.993, 66t, $-184.37) | BASELINE |
| `t_ema=200, af=0.02/0.01/0.15` | -1.36 | 0% (5) | -43.92% (47.4%, PF 0.45, 123t) | -25.85% (28.7%, PF 0.45, S -1.96, p=0.976, 54t, $-163.38) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, af=0.02/0.01/0.20` | -1.37 | 0% (5) | -44.00% (47.4%, PF 0.45, 123t) | -25.32% (28.2%, PF 0.45, S -1.90, p=0.978, 54t, $-161.27) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, af=0.02/0.02/0.15` | -1.40 | 0% (5) | -56.13% (57.2%, PF 0.41, 158t) | -30.88% (32.5%, PF 0.38, S -2.57, p=0.994, 65t, $-179.69) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

## 3. Strategy-Agnostic Walk-Forward Summary (Rolling, 180d Train -> 90d Test, Min Train Trades=8)

| Strategy | Folds | Positive Folds | Compounded Blind OOS | Avg OOS Sharpe | Worst Fold MaxDD | Fallbacks | WF Gate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 5 | 0/5 (0%) | -52.35% | -2.31 | 28.41% | 5 | **CAUTION** |
| `keltner_breakout` | 5 | 0/5 (0%) | -51.62% | -2.42 | 24.50% | 5 | **CAUTION** |
| `supertrend_rsi` | 5 | 0/5 (0%) | -35.43% | -1.89 | 19.99% | 4 | **CAUTION** |
| `dual_ema_adx` | 5 | 0/5 (0%) | -25.95% | -2.16 | 14.66% | 3 | **CAUTION** |
| `ichimoku` | 5 | 0/5 (0%) | -64.59% | -3.09 | 38.39% | 4 | **CAUTION** |
| `custom` | 5 | 1/5 (20%) | -8.53% | -0.50 | 13.78% | 3 | **CAUTION** |
| `parabolic_sar` | 5 | 0/5 (0%) | -59.10% | -3.37 | 32.64% | 5 | **CAUTION** |

## 4. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)

### `custom` (CAUTION (DEFENSIVE_ONLY))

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

