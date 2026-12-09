# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-09 15:22 UTC
- **Active Strategy:** `custom`
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Data Window:** 2024-09-18 21:00 UTC to 2026-12-09 11:00 UTC (19479 evaluated `HOUR_1` bars; gaps detected: `0`)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Stop/Cooldown Config:** ATR `14` x `3.0`, Cooldown `3` HOUR_4 bars, LeaderGate `BTC_USDT Regime`
- **Active Risk Config:** Risk/Trade `2.00%`, Max Asset `35%`, Min Reserve `10%`, MaxPos `3`, MaxOpenRisk `4.50%`, DD Halt `25%`

## 1. Market Rules & Buy-and-Hold Benchmark (Archived Pre-Migration Baseline)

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
| Final Net-Liquidation Equity | $614.91 |
| Total Return | +53.73% (vs. Equal-Weight B&H -35.54%) |
| CAGR | +21.35% |
| Max Drawdown | 11.06% (vs. Equal-Weight B&H 71.88%) |
| Calmar Ratio | 1.93 |
| Annualized Sharpe Ratio | 1.23 |
| Bootstrap p-Value (1000 resamples) | 0.0050 |
| Total Closed Trades | 51 (Open at end: 0) |
| Win Rate | 47.1% |
| Profit Factor | 2.38 |
| Expectancy | $+4.21 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $+214.91 / $+111.46 / $+103.45 |
| Live Circuit-Breaker Breaches (Daily 8% / DD 25%) | 0 / 0 |
| Trades by Symbol | {'BTC_USDT': 20, 'ETH_USDT': 9, 'SOL_USDT': 11, 'LINK_USDT': 11} |
| Skipped (< minAmount) | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} |
| Skipped (Reserve / Portfolio Risk Cap) | 0 / 6 |
| Full Buy/Sell Trade Log | `reports/strategy_backtest_trades.md` |

## 3. True Blind Walk-Forward Validation (Rolling, 180d Train -> 90d Unseen Test, Step 90d)

| Fold | Unseen Test Period (UTC) | Train-Selected Plateau | Train Return | Blind OOS Return | Blind OOS MaxDD | Blind OOS Sharpe | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-03-17 to 2025-06-15 | `t_ema=150, st=4.0, adx>=21, trail=4.0` | +16.00% | +0.19% | 6.56% | 0.13 | 9 | 1.03 |
| Fold 2 | 2025-06-15 to 2025-09-13 | `t_ema=200, st=4.0, adx>=21, trail=5.0` | +5.09% | +13.33% | 5.21% | 3.20 | 5 | 6.49 |
| Fold 3 | 2025-09-13 to 2025-12-12 | `t_ema=200, st=4.0, adx>=18, trail=4.5` | +23.93% | -0.94% | 3.78% | -0.34 | 4 | 0.72 |
| Fold 4 | 2025-12-12 to 2026-03-12 | `t_ema=200, st=4.0, adx>=21, trail=4.5` | +12.44% | +0.00% | 0.00% | 0.00 | 0 | 0.00 |
| Fold 5 | 2026-03-12 to 2026-06-10 | `baseline (fallback)` | +1.30% | -0.73% | 8.41% | -0.05 | 10 | 0.86 |
| Fold 6 | 2026-06-10 to 2026-09-08 | `t_ema=150, st=4.0, adx>=21, trail=4.0` | +2.18% | -0.38% | 5.18% | -0.05 | 7 | 0.95 |
| Fold 7 | 2026-09-08 to 2026-12-07 | `t_ema=200, st=4.0, adx>=21, trail=4.0` | +4.82% | +4.14% | 4.62% | 1.22 | 4 | 3.69 |

**Blind Walk-Forward Compounded OOS Return:** `+15.83%` | **Positive Folds:** `3/7` (43%) | **Avg OOS Sharpe:** `0.59` | **Baseline Fallbacks:** `1`.

## 4. Market-Regime Performance Breakdown (180-Day Segments; Bull >= +20%, Bear <= -20%)

| Segment | Period (UTC) | Regime | Benchmark B&H | Strategy Return | MaxDD | Sharpe | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Seg 1 | 2024-09-18 to 2025-03-17 | **BULL** | `BTC_USDT` +39.44% | +16.78% | 8.07% | 1.63 | 14 | 2.74 |
| Seg 2 | 2025-03-17 to 2025-09-13 | **BULL** | `BTC_USDT` +38.10% | +23.05% | 11.06% | 2.07 | 14 | 3.16 |
| Seg 3 | 2025-09-13 to 2026-03-12 | **BEAR** | `BTC_USDT` -39.47% | +1.30% | 3.74% | 0.47 | 3 | 2.11 |
| Seg 4 | 2026-03-12 to 2026-09-08 | **SIDEWAYS** | `BTC_USDT` +11.86% | +3.05% | 8.41% | 0.45 | 15 | 1.36 |
| Seg 5 | 2026-09-08 to 2026-12-09 | **BEAR** | `BTC_USDT` -38.07% | +4.14% | 4.37% | 1.30 | 4 | 3.99 |

| Regime Aggregate | Segments | Avg Strategy Return | Avg Benchmark B&H | Worst MaxDD | Avg Sharpe | Total Trades |
| --- | --- | --- | --- | --- | --- | --- |
| **BULL** | 2 | +19.91% | +38.77% | 11.06% | 1.85 | 28 |
| **SIDEWAYS** | 1 | +3.05% | +11.86% | 8.41% | 0.45 | 15 |
| **BEAR** | 2 | +2.72% | -38.77% | 4.37% | 0.89 | 7 |

## 5. `minAmount` & Canary Capital Feasibility (USDT)

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 50 | 2 | {'BTC_USDT': 1, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.78% |
| $100 | 50 | 2 | {'BTC_USDT': 1, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.78% |
| $150 | 51 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.73% |
| $200 | 51 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.73% |
| $300 | 51 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.73% |
| $400 | 51 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.73% |
| $500 | 51 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 1} | +53.72% |
| $1000 | 51 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +51.26% |
| $2500 | 51 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +51.26% |
| $5000 | 51 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +51.26% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$1000`.
