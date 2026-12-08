# Anti-Overfitting Strategy Optimization Report

- **Generated:** 2026-12-08 02:21 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), net-liquidation end valuation
- **Train Window (70%):** `2024-10-20` to `2026-04-18` (13074 bars) | Equal-Weight B&H: `-17.02%` (MaxDD `61.34%`)
- **Untouched Holdout Window (30%):** `2026-04-18` to `2026-12-08` (5604 bars) | Equal-Weight B&H: `-32.70%` (MaxDD `53.51%`)
- **Anti-Overfitting Guardrails:** `min_train_trades >= 25`, `max_train_drawdown <= 30.0%`, `neighbor_profitable_ratio >= 50%`, ranked strictly by L1-neighbor `plateau_score` on Train only (Holdout is NEVER used for selection).
- **Important:** This script is strictly read-only and never modifies `config/agent_config.toml`. Review the unseen Holdout verdicts before manually adopting any parameter block.

## 1. Cross-Strategy Summary (Train-Selected Plateau vs. Untouched Holdout)

| Strategy | Grid Profitable (Train) | Current Config Holdout | Best Plateau Candidate (Selected on Train) | Train Ret / MaxDD / PF | Holdout Ret / MaxDD / PF / ExclTop3 | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| `donchian_ema` | 20/27 (20 robust) | -13.90% (DD 18.6%) | `ema=250, ent=30, ext=10` | +10.19% / 22.3% / 1.08 | -15.60% / 19.8% / 0.64 / $-122.58 | **CAUTION (DEFENSIVE_ONLY)** |
| `keltner_breakout` | 17/36 (16 robust) | -13.90% (DD 19.8%) | `t_ema=200, c_ema=20, up=2.5, ex=1.0` | +11.95% / 25.0% / 1.15 | -5.39% / 15.0% / 0.80 / $-82.04 | **CAUTION (DEFENSIVE_ONLY)** |
| `supertrend_rsi` | 70/72 (70 robust) | -2.26% (DD 13.6%) | `t_ema=200, st=10x3.5, rsi=45-80` | +18.00% / 17.0% / 1.32 | -6.40% / 13.7% / 0.77 / $-82.62 | **CAUTION (DEFENSIVE_ONLY)** |
| `dual_ema_adx` | 32/54 (32 robust) | -12.13% (DD 15.5%) | `t_ema=150, ema=20/45, adx>=25` | +12.88% / 13.6% / 1.27 | -9.00% / 14.4% / 0.60 / $-67.66 | **CAUTION (DEFENSIVE_ONLY)** |
| `ichimoku` | 0/24 (0 robust) | -13.88% (DD 17.4%) | `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -6.86% / 25.7% / 0.87 | -1.63% / 11.6% / 0.92 / $-57.73 | **FAIL (NO_ROBUST_PLATEAU)** |

## 2. Per-Strategy Top Plateau Candidates vs. Current Config

### `donchian_ema` (Grid: 27 variants, 20 profitable on Train, 20 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +7.54% (23.3%, PF 1.05, 193t) | -13.90% (18.6%, PF 0.67, 89t, $-116.10) | BASELINE |
| `ema=250, ent=30, ext=10` | 0.31 | 100% (6) | +10.19% (22.3%, PF 1.08, 180t) | -15.60% (19.8%, PF 0.64, 89t, $-122.58) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=30, ext=15` | 0.27 | 100% (5) | +10.54% (23.8%, PF 1.09, 164t) | -12.94% (17.8%, PF 0.68, 79t, $-108.95) | CAUTION (DEFENSIVE_ONLY) |
| `ema=250, ent=40, ext=10` | 0.25 | 100% (5) | +7.21% (19.4%, PF 1.07, 170t) | -16.44% (21.7%, PF 0.61, 86t, $-126.81) | CAUTION (DEFENSIVE_ONLY) |

### `keltner_breakout` (Grid: 36 variants, 17 profitable on Train, 16 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +0.36% (22.5%, PF 0.99, 195t) | -13.90% (19.8%, PF 0.64, 83t, $-117.47) | BASELINE |
| `t_ema=200, c_ema=20, up=2.5, ex=1.0` | 0.31 | 100% (5) | +11.95% (25.0%, PF 1.15, 136t) | -5.39% (15.0%, PF 0.80, 53t, $-82.04) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=2.5, ex=0.5` | 0.24 | 100% (6) | +10.59% (21.4%, PF 1.14, 148t) | -9.61% (17.8%, PF 0.67, 60t, $-88.65) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, c_ema=20, up=2.0, ex=1.0` | 0.22 | 100% (6) | +7.08% (22.5%, PF 1.06, 169t) | -11.29% (17.9%, PF 0.69, 71t, $-103.99) | CAUTION (DEFENSIVE_ONLY) |

### `supertrend_rsi` (Grid: 72 variants, 70 profitable on Train, 70 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +14.96% (17.2%, PF 1.23, 111t) | -2.26% (13.6%, PF 0.92, 53t, $-73.13) | BASELINE |
| `t_ema=200, st=10x3.5, rsi=45-80` | 0.80 | 100% (7) | +18.00% (17.0%, PF 1.32, 104t) | -6.40% (13.7%, PF 0.77, 52t, $-82.62) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, st=10x3.5, rsi=50-80` | 0.80 | 100% (7) | +18.00% (17.0%, PF 1.32, 104t) | -6.40% (13.7%, PF 0.77, 52t, $-82.62) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, st=20x3.5, rsi=45-80` | 0.79 | 100% (7) | +17.80% (17.1%, PF 1.32, 105t) | +1.54% (12.4%, PF 1.07, 46t, $-46.47) | PASS |

### `dual_ema_adx` (Grid: 54 variants, 32 profitable on Train, 32 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | +9.60% (17.3%, PF 1.19, 87t) | -12.13% (15.5%, PF 0.49, 41t, $-79.82) | BASELINE |
| `t_ema=150, ema=20/45, adx>=25` | 0.60 | 86% (7) | +12.88% (13.6%, PF 1.27, 92t) | -9.00% (14.4%, PF 0.60, 40t, $-67.66) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=150, ema=15/55, adx>=25` | 0.59 | 86% (7) | +13.31% (13.5%, PF 1.27, 92t) | -9.00% (14.3%, PF 0.60, 40t, $-67.66) | CAUTION (DEFENSIVE_ONLY) |
| `t_ema=200, ema=20/45, adx>=25` | 0.57 | 86% (7) | +11.50% (15.3%, PF 1.24, 88t) | -10.22% (15.5%, PF 0.56, 40t, $-72.15) | CAUTION (DEFENSIVE_ONLY) |

### `ichimoku` (Grid: 24 variants, 0 profitable on Train, 0 passed all guardrails)

| Candidate | Plateau Score | Nbr Prof% | Train Ret (MaxDD, PF, Trades) | Unseen Holdout Ret (MaxDD, PF, Trades, ExclTop3) | Verdict |
| --- | --- | --- | --- | --- | --- |
| *Current Config* | N/A | N/A | -10.53% (27.3%, PF 0.82, 205t) | -13.88% (17.4%, PF 0.59, 110t, $-106.23) | BASELINE |
| `crypto_20_60_120_30, fk=1, ch=1, ex=kumo_break` | -0.37 | 0% (5) | -6.86% (25.7%, PF 0.87, 151t) | -1.63% (11.6%, PF 0.92, 53t, $-57.73) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=1, ch=0, ex=kumo_break` | -0.42 | 0% (5) | -4.12% (25.0%, PF 0.89, 160t) | -1.05% (11.3%, PF 0.95, 56t, $-55.59) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |
| `crypto_20_60_120_30, fk=0, ch=1, ex=kumo_break` | -0.48 | 0% (5) | -11.34% (28.1%, PF 0.83, 171t) | -4.54% (13.6%, PF 0.83, 62t, $-73.95) | FAIL (NO_ROBUST_PLATEAU) (nbr_prof<50%, train_return<=0) |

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
trend_ema_period = 200
st_atr_period = 10
st_multiplier = "3.5"
rsi_period = 14
rsi_min = "45"
rsi_max = "80"
require_fresh_flip = true
```

### `dual_ema_adx` (CAUTION (DEFENSIVE_ONLY))

```toml
[strategy.dual_ema_adx]
trend_ema_period = 150
fast_ema_period = 20
slow_ema_period = 45
adx_period = 14
adx_threshold = "25"
require_fresh_signal = true
```

