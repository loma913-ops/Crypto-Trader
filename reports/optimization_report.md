# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-07 22:19 UTC
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2024-10-20` to `2026-04-18` (3268 bars) | Equal-Weight B&H: `-15.73%` (MaxDD `61.25%`)
- **Untouched Holdout Window (30%):** `2026-04-18` to `2026-12-07` (1401 bars) | Equal-Weight B&H: `-33.14%` (MaxDD `53.28%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 25/27 (25 robust) | -0.22% (DD 12.8%) | `ema=250, ent=30, ext=10` | +15.81% / 14.9% / 1.29 | -2.17% / 14.8% / 0.91 / $-65.26 | **CAUTION (DEFENSIVE_ONLY)** |
| `keltner_breakout` | 34/36 (34 robust) | -1.68% (DD 10.8%) | `t_ema=200, c_ema=20, up=2.0, ex=0.5` | +10.99% / 16.4% / 1.22 | -1.68% / 10.8% / 0.91 / $-59.84 | **CAUTION (DEFENSIVE_ONLY)** |
| `supertrend_rsi` | 22/72 (22 robust) | +2.75% (DD 12.2%) | `t_ema=200, st=14x3.0, rsi=45-80` | +3.32% / 12.0% / 1.07 | +2.75% / 12.2% / 1.13 / $-55.53 | **PASS** |
| `dual_ema_adx` | 34/54 (34 robust) | -7.61% (DD 13.0%) | `t_ema=200, ema=15/55, adx>=25` | +10.64% / 11.9% / 1.25 | -8.30% / 13.0% / 0.59 / $-66.27 | **CAUTION (DEFENSIVE_ONLY)** |
| `ichimoku` | 0/24 (0 robust) | -10.58% (DD 14.3%) | `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -5.62% / 25.7% / 0.87 | -1.51% / 11.4% / 0.93 / $-57.31 | **FAIL (NO_ROBUST_PLATEAU)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 25 profitable on Train, 25 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +11.95% (15.4%, PF 1.19, 127t) | -0.22% (12.8%, PF 0.99, 44t, $-57.26) | BASELINE |
| `ema=250, ent=30, ext=10` | 0.70 | 100% (6) | +15.81% (14.9%, PF 1.29, 115t) | -2.17% (14.8%, PF 0.91, 45t, $-65.26) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=30, ext=8` | 0.63 | 100% (5) | +11.91% (13.1%, PF 1.23, 120t) | -1.83% (15.0%, PF 0.92, 46t, $-64.23) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=40, ext=8` | 0.59 | 100% (4) | +5.88% (13.1%, PF 1.12, 112t) | +2.31% (13.7%, PF 1.12, 40t, $-47.91) | PASS |

### `keltner_breakout` (Grid: 36 variants, 34 profitable on Train, 34 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +10.99% (16.4%, PF 1.22, 108t) | -1.68% (10.8%, PF 0.91, 37t, $-59.84) | BASELINE |
| `t_ema=200, c_ema=20, up=2.0, ex=0.5` | 0.44 | 100% (7) | +10.99% (16.4%, PF 1.22, 108t) | -1.68% (10.8%, PF 0.91, 37t, $-59.84) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=2.0, ex=1.0` | 0.39 | 100% (6) | +10.65% (18.4%, PF 1.19, 104t) | -2.22% (10.7%, PF 0.88, 36t, $-59.25) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=2.0, ex=0.0` | 0.37 | 100% (6) | +9.32% (14.0%, PF 1.22, 120t) | -0.47% (12.0%, PF 0.98, 40t, $-56.17) | CAUTION (DEFENSIVE_ONLY) |

### `supertrend_rsi` (Grid: 72 variants, 22 profitable on Train, 22 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +3.32% (12.0%, PF 1.07, 68t) | +2.75% (12.2%, PF 1.13, 36t, $-55.53) | BASELINE |
| `t_ema=200, st=14x3.0, rsi=45-80` | 0.15 | 86% (7) | +3.32% (12.0%, PF 1.07, 68t) | +2.75% (12.2%, PF 1.13, 36t, $-55.53) | PASS |
| `t_ema=200, st=14x3.0, rsi=50-80` | 0.15 | 86% (7) | +3.32% (12.0%, PF 1.07, 68t) | +2.75% (12.2%, PF 1.13, 36t, $-55.53) | PASS |
| `t_ema=200, st=10x3.0, rsi=45-80` | 0.15 | 83% (6) | +3.98% (13.1%, PF 1.10, 66t) | +5.16% (10.2%, PF 1.28, 35t, $-45.94) | PASS |

### `dual_ema_adx` (Grid: 54 variants, 34 profitable on Train, 34 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +10.16% (13.1%, PF 1.25, 76t) | -7.61% (13.0%, PF 0.61, 33t, $-63.70) | BASELINE |
| `t_ema=200, ema=15/55, adx>=25` | 0.64 | 86% (7) | +10.64% (11.9%, PF 1.25, 78t) | -8.30% (13.0%, PF 0.59, 34t, $-66.27) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=20/45, adx>=25` | 0.64 | 86% (7) | +10.49% (11.8%, PF 1.25, 78t) | -7.61% (13.0%, PF 0.61, 33t, $-63.70) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=15/65, adx>=20` | 0.62 | 100% (5) | +11.76% (15.8%, PF 1.26, 88t) | +1.17% (10.5%, PF 1.07, 35t, $-41.17) | PASS |

### `ichimoku` (Grid: 24 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -7.49% (26.6%, PF 0.84, 194t) | -10.58% (14.3%, PF 0.66, 97t, $-93.39) | BASELINE |
| `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -0.33 | 0% (5) | -5.62% (25.7%, PF 0.87, 151t) | -1.51% (11.4%, PF 0.93, 53t, $-57.31) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=1, ch=0, ex=kumo_break` | -0.38 | 0% (5) | -3.35% (25.4%, PF 0.89, 160t) | -0.95% (11.1%, PF 0.96, 56t, $-55.27) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -0.44 | 0% (5) | -10.30% (28.1%, PF 0.83, 171t) | -4.42% (13.5%, PF 0.83, 62t, $-73.55) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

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
upper_atr_multiplier = "2.0"
exit_atr_multiplier = "0.5"
```

### `supertrend_rsi` (PASS)

```toml
[strategy.supertrend_rsi]
trend_ema_period = 200
st_atr_period = 14
st_multiplier = "3.0"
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
slow_ema_period = 55
adx_period = 14
adx_threshold = "25"
require_fresh_signal = true
```

