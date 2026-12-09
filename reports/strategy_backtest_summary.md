# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-09 15:14 UTC
- **Active Strategy:** `custom`
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Data Window:** 2024-09-18 21:00 UTC to 2026-12-09 11:00 UTC (19479 evaluated `HOUR_1` bars; gaps detected: `0`)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Stop/Cooldown Config:** ATR `14` x `3.0`, Cooldown `3` HOUR_4 bars, LeaderGate `BTC_USDT Regime`
- **Active Risk Config:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, MaxPos `3`, MaxOpenRisk `2.50%`, DD Halt `20%`

## 1. Live Poloniex Market Rules & Buy-and-Hold Benchmark

| Symbol | State | Price Scale | Quantity Scale | Min Amount | Window B&H Return | Window B&H MaxDD |
| --- | --- | --- | --- | --- | --- | --- |
| `BTC_USDT` | NORMAL | 2 | 6 | 1 USDT | -19.32% | 67.18% |
| `ETH_USDT` | NORMAL | 2 | 6 | 1 USDT | -38.07% | 73.94% |
| `SOL_USDT` | NORMAL | 3 | 6 | 1 USDT | -53.54% | 81.28% |
| `LINK_USDT` | NORMAL | 4 | 5 | 1 USDT | -31.22% | 77.02% |
| **Equal-Weight Basket** | N/A | N/A | N/A | N/A | **-35.54%** | **71.88%** |

## 2. Baseline Backtest ($400.00 USDT Seed)

| Metric | Value |
| --- | --- |
| Initial Capital | $400.00 |
| Final Net-Liquidation Equity | $513.40 |
| Total Return | +28.35% (vs. Equal-Weight B&H -35.54%) |
| CAGR | +11.89% |
| Max Drawdown | 6.35% (vs. Equal-Weight B&H 71.88%) |
| Calmar Ratio | 1.87 |
| Annualized Sharpe Ratio | 1.17 |
| Bootstrap p-Value (1000 resamples) | 0.0140 |
| Total Closed Trades | 50 (Open at end: 0) |
| Win Rate | 44.0% |
| Profit Factor | 2.30 |
| Expectancy | $+2.27 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $+113.40 / $+68.42 / $+44.97 |
| Live Circuit-Breaker Breaches (Daily 5% / DD 20%) | 0 / 0 |
| Trades by Symbol | {'BTC_USDT': 20, 'ETH_USDT': 9, 'SOL_USDT': 11, 'LINK_USDT': 10} |
| Skipped (< minAmount) | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} |
| Skipped (Reserve / Portfolio Risk Cap) | 0 / 10 |
| Full Buy/Sell Trade Log | `reports/strategy_backtest_trades.md` |

## 3. True Blind Walk-Forward Validation (Rolling, 180d Train -> 90d Unseen Test, Step 90d)

| Fold | Unseen Test Period (UTC) | Train-Selected Plateau | Train Return | Blind OOS Return | Blind OOS MaxDD | Blind OOS Sharpe | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-03-17 to 2025-06-15 | `t_ema=150, st=4.0, adx>=21, trail=4.0` | +8.47% | +0.48% | 3.37% | 0.25 | 9 | 1.15 |
| Fold 2 | 2025-06-15 to 2025-09-13 | `t_ema=200, st=4.0, adx>=21, trail=5.0` | +4.13% | +6.55% | 3.33% | 2.87 | 5 | 4.74 |
| Fold 3 | 2025-09-13 to 2025-12-12 | `t_ema=200, st=4.0, adx>=21, trail=5.0` | +12.67% | +0.97% | 2.14% | 0.81 | 3 | 2.21 |
| Fold 4 | 2025-12-12 to 2026-03-12 | `t_ema=200, st=4.0, adx>=21, trail=4.0` | +6.45% | +0.00% | 0.00% | 0.00 | 0 | 0.00 |
| Fold 5 | 2026-03-12 to 2026-06-10 | `baseline (fallback)` | +0.97% | -0.71% | 4.66% | -0.17 | 9 | 0.79 |
| Fold 6 | 2026-06-10 to 2026-09-08 | `t_ema=150, st=4.0, adx>=21, trail=4.0` | +0.90% | +0.62% | 3.08% | 0.34 | 7 | 1.14 |
| Fold 7 | 2026-09-08 to 2026-12-07 | `t_ema=150, st=3.0, adx>=15, trail=4.5` | +7.12% | -6.05% | 8.39% | -2.67 | 11 | 0.16 |

**Blind Walk-Forward Compounded OOS Return:** `+1.46%` | **Positive Folds:** `4/7` (57%) | **Avg OOS Sharpe:** `0.20` | **Baseline Fallbacks:** `1`.

## 4. Market-Regime Performance Breakdown (180-Day Segments; Bull >= +20%, Bear <= -20%)

| Segment | Period (UTC) | Regime | Benchmark B&H | Strategy Return | MaxDD | Sharpe | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Seg 1 | 2024-09-18 to 2025-03-17 | **BULL** | `BTC_USDT` +39.44% | +8.85% | 4.46% | 1.55 | 14 | 2.63 |
| Seg 2 | 2025-03-17 to 2025-09-13 | **BULL** | `BTC_USDT` +38.10% | +13.22% | 6.35% | 1.98 | 14 | 3.06 |
| Seg 3 | 2025-09-13 to 2026-03-12 | **BEAR** | `BTC_USDT` -39.47% | +0.97% | 2.14% | 0.58 | 3 | 2.21 |
| Seg 4 | 2026-03-12 to 2026-09-08 | **SIDEWAYS** | `BTC_USDT` +11.86% | +2.18% | 5.16% | 0.48 | 14 | 1.39 |
| Seg 5 | 2026-09-08 to 2026-12-09 | **BEAR** | `BTC_USDT` -38.07% | +2.05% | 2.55% | 1.13 | 4 | 3.25 |

| Regime Aggregate | Segments | Avg Strategy Return | Avg Benchmark B&H | Worst MaxDD | Avg Sharpe | Total Trades |
| --- | --- | --- | --- | --- | --- | --- |
| **BULL** | 2 | +11.04% | +38.77% | 6.35% | 1.77 | 28 |
| **SIDEWAYS** | 1 | +2.18% | +11.86% | 5.16% | 0.48 | 14 |
| **BEAR** | 2 | +1.51% | -38.77% | 2.55% | 0.85 | 7 |

## 5. `minAmount` & Canary Capital Feasibility (USDT)

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 47 | 3 | {'BTC_USDT': 0, 'ETH_USDT': 1, 'SOL_USDT': 1, 'LINK_USDT': 1} | +28.39% |
| $100 | 49 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 1, 'LINK_USDT': 0} | +28.27% |
| $150 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.36% |
| $200 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $300 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $400 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $450 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $500 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $1000 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $2500 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $5000 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$150`.
