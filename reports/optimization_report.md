# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-08 01:18 UTC
- **Timeframe:** `HOUR_1` (3600s)
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2024-09-19` to `2026-04-09` (13600 bars) | Equal-Weight B&H: `-15.12%` (MaxDD `61.32%`)
- **Untouched Holdout Window (30%):** `2026-04-09` to `2026-12-08` (5829 bars) | Equal-Weight B&H: `-27.89%` (MaxDD `53.50%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 0/27 (0 robust) | -16.45% (DD 19.6%) | `ema=250, ent=30, ext=15` | -55.34% / 59.6% / 0.63 | -14.94% / 18.7% / 0.72 / $-113.14 | **FAIL (NO_ROBUST_PLATEAU)** |
| `keltner_breakout` | 0/36 (0 robust) | -25.16% (DD 25.5%) | `t_ema=150, c_ema=20, up=2.5, ex=0.5` | -28.62% / 38.8% / 0.74 | -17.82% / 19.4% / 0.55 / $-116.52 | **FAIL (NO_ROBUST_PLATEAU)** |
| `supertrend_rsi` | 0/72 (0 robust) | -16.55% (DD 19.6%) | `t_ema=150, st=20x4.0, rsi=45-75` | -29.93% / 41.3% / 0.73 | -15.43% / 16.8% / 0.60 / $-110.57 | **FAIL (NO_ROBUST_PLATEAU)** |
| `dual_ema_adx` | 0/54 (0 robust) | -20.54% (DD 22.4%) | `t_ema=200, ema=20/55, adx>=20` | -42.18% / 49.9% / 0.68 | -20.50% / 23.2% / 0.59 / $-140.90 | **FAIL (NO_ROBUST_PLATEAU)** |
| `ichimoku` | 0/24 (0 robust) | -42.33% (DD 42.9%) | `crypto_15_45_90_30, fk=1, ch=1, ex=kumo_break` | -61.46% / 66.8% / 0.66 | -40.90% / 42.4% / 0.45 / $-213.79 | **FAIL (NO_ROBUST_PLATEAU)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -59.98% (62.4%, PF 0.60, 574t) | -16.45% (19.6%, PF 0.72, 203t, $-121.71) | BASELINE |
| `ema=250, ent=30, ext=15` | -1.08 | 0% (5) | -55.34% (59.6%, PF 0.63, 514t) | -14.94% (18.7%, PF 0.72, 182t, $-113.14) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `ema=250, ent=20, ext=15` | -1.09 | 0% (4) | -60.27% (63.3%, PF 0.62, 591t) | -13.75% (18.6%, PF 0.77, 202t, $-107.33) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `ema=250, ent=40, ext=15` | -1.09 | 0% (4) | -55.39% (59.0%, PF 0.61, 474t) | -22.80% (24.0%, PF 0.59, 176t, $-142.60) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `keltner_breakout` (Grid: 36 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -46.96% (53.2%, PF 0.67, 488t) | -25.16% (25.5%, PF 0.56, 174t, $-150.77) | BASELINE |
| `t_ema=150, c_ema=20, up=2.5, ex=0.5` | -0.87 | 0% (6) | -28.62% (38.8%, PF 0.74, 345t) | -17.82% (19.4%, PF 0.55, 116t, $-116.52) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=150, c_ema=20, up=2.5, ex=1.0` | -0.88 | 0% (5) | -34.10% (43.3%, PF 0.70, 330t) | -21.03% (22.0%, PF 0.49, 114t, $-131.55) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, c_ema=20, up=2.5, ex=0.5` | -0.89 | 0% (6) | -30.66% (40.6%, PF 0.72, 339t) | -17.43% (19.0%, PF 0.56, 114t, $-114.91) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `supertrend_rsi` (Grid: 72 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -50.61% (52.9%, PF 0.55, 353t) | -16.55% (19.6%, PF 0.64, 143t, $-116.76) | BASELINE |
| `t_ema=150, st=20x4.0, rsi=45-75` | -0.84 | 0% (6) | -29.93% (41.3%, PF 0.73, 278t) | -15.43% (16.8%, PF 0.60, 108t, $-110.57) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=150, st=20x4.0, rsi=50-75` | -0.84 | 0% (6) | -29.93% (41.3%, PF 0.73, 278t) | -15.43% (16.8%, PF 0.60, 108t, $-110.57) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=150, st=14x4.0, rsi=45-75` | -0.86 | 0% (7) | -36.69% (46.2%, PF 0.67, 286t) | -13.66% (18.6%, PF 0.63, 108t, $-103.49) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `dual_ema_adx` (Grid: 54 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -49.90% (54.6%, PF 0.56, 350t) | -20.54% (22.4%, PF 0.60, 141t, $-137.31) | BASELINE |
| `t_ema=200, ema=20/55, adx>=20` | -0.95 | 0% (7) | -42.18% (49.9%, PF 0.68, 389t) | -20.50% (23.2%, PF 0.59, 140t, $-140.90) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, ema=15/55, adx>=20` | -0.96 | 0% (6) | -43.13% (51.3%, PF 0.68, 397t) | -22.55% (24.8%, PF 0.55, 148t, $-147.66) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `t_ema=200, ema=25/55, adx>=20` | -0.96 | 0% (6) | -41.77% (49.5%, PF 0.68, 385t) | -20.90% (22.4%, PF 0.59, 142t, $-141.50) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

### `ichimoku` (Grid: 24 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -74.80% (76.6%, PF 0.55, 820t) | -42.33% (42.9%, PF 0.42, 302t, $-216.83) | BASELINE |
| `crypto_15_45_90_30, fk=1, ch=1, ex=kumo_break` | -1.09 | 0% (6) | -61.46% (66.8%, PF 0.66, 657t) | -40.90% (42.4%, PF 0.45, 256t, $-213.79) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -1.10 | 0% (5) | -63.24% (67.4%, PF 0.64, 604t) | -35.88% (37.3%, PF 0.48, 215t, $-193.68) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |
| `crypto_15_45_90_30, fk=1, ch=0, ex=kumo_break` | -1.11 | 0% (6) | -65.96% (70.6%, PF 0.65, 698t) | -41.57% (43.2%, PF 0.47, 274t, $-215.61) | FAIL (NO_ROBUST_PLATEAU) (dd>30.0%, nbr_prof<50%, train_return<=0) |

## 3. Candidate TOML Blocks for Human Review (PASS / CAUTION Only)

No strategy produced a parameter plateau that passed both Train guardrails and Holdout checks. Keep conservative literature defaults rather than tuning further.
