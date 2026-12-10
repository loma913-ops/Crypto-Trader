# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-10 16:40 UTC
- **Active Strategy:** `custom`
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Data Window:** 2025-01-27 07:00 UTC to 2026-12-09 17:00 UTC (16355 evaluated `HOUR_1` bars; gaps detected: `0`)
- **Watchlist:** BTC_USDC, ETH_USDC, SOL_USDC, LINK_USDC
- **Cost Assumptions:** Taker fee `0.80%` + Slippage `0.20%` per leg
- **Shared Stop/Cooldown Config:** ATR `14` x `3.0`, Cooldown `3` HOUR_4 bars, LeaderGate `BTC_USDC Regime`
- **Active Risk Config:** Risk/Trade `2.00%`, Max Asset `35%`, Min Reserve `10%`, MaxPos `3`, MaxOpenRisk `4.50%`, DD Halt `25%`

## 1. Live Kraken Market Rules & Buy-and-Hold Benchmark

| Symbol | State | Price Scale | Quantity Scale | Min Amount | Window B&H Return | Window B&H MaxDD |
| --- | --- | --- | --- | --- | --- | --- |
| `BTC_USDC` | NORMAL | 2 | 8 | 0.5 USDC | -48.65% | 67.25% |
| `ETH_USDC` | NORMAL | 2 | 8 | 0.5 USDC | -51.21% | 74.09% |
| `SOL_USDC` | NORMAL | 2 | 8 | 0.5 USDC | -72.78% | 78.56% |
| `LINK_USDC` | NORMAL | 5 | 8 | 0.5 USDC | -67.93% | 74.65% |
| **Equal-Weight Basket** | N/A | N/A | N/A | N/A | **-60.14%** | **71.98%** |

## 2. Baseline Backtest ($400.00 USDC Seed)

| Metric | Value |
| --- | --- |
| Initial Capital | $400.00 |
| Final Net-Liquidation Equity | $456.27 |
| Total Return | +14.07% (vs. Equal-Weight B&H -60.14%) |
| CAGR | +7.31% |
| Max Drawdown | 14.09% (vs. Equal-Weight B&H 71.98%) |
| Calmar Ratio | 0.52 |
| Annualized Sharpe Ratio | 0.59 |
| Bootstrap p-Value (1000 resamples) | 0.1990 |
| Total Closed Trades | 28 (Open at end: 0) |
| Win Rate | 39.3% |
| Profit Factor | 1.61 |
| Expectancy | $+2.01 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $+56.27 / $+97.36 / $-41.09 |
| Live Circuit-Breaker Breaches (Daily 8% / DD 25%) | 0 / 0 |
| Trades by Symbol | {'BTC_USDC': 11, 'ETH_USDC': 6, 'SOL_USDC': 5, 'LINK_USDC': 6} |
| Skipped (< minAmount) | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 1, 'LINK_USDC': 0} |
| Skipped (Reserve / Portfolio Risk Cap) | 0 / 3 |
| Full Buy/Sell Trade Log | `reports/strategy_backtest_trades.md` |

## 3. True Blind Walk-Forward Validation (Rolling, 180d Train -> 90d Unseen Test, Step 90d)

| Fold | Unseen Test Period (UTC) | Train-Selected Plateau | Train Return | Blind OOS Return | Blind OOS MaxDD | Blind OOS Sharpe | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-07-26 to 2025-10-24 | `t_ema=250, st=4.5, adx>=21, trail=4.5` | +24.99% | -5.24% | 11.61% | -1.21 | 9 | 0.25 |
| Fold 2 | 2025-10-24 to 2026-01-22 | `t_ema=200, st=4.5, adx>=21, trail=4.5` | +22.06% | +0.00% | 0.00% | 0.00 | 0 | 0.00 |
| Fold 3 | 2026-01-22 to 2026-04-22 | `baseline (fallback)` | -6.12% | +1.39% | 5.16% | 0.60 | 0 | 0.00 |
| Fold 4 | 2026-04-22 to 2026-07-21 | `baseline (fallback)` | +1.39% | +1.06% | 4.62% | 0.49 | 3 | 1.66 |
| Fold 5 | 2026-07-21 to 2026-10-19 | `baseline (fallback)` | -1.31% | +7.00% | 5.89% | 1.44 | 5 | 3.65 |

**Blind Walk-Forward Compounded OOS Return:** `+3.90%` | **Positive Folds:** `3/5` (60%) | **Avg OOS Sharpe:** `0.26` | **Baseline Fallbacks:** `3`.

## 4. Market-Regime Performance Breakdown (180-Day Segments; Bull >= +20%, Bear <= -20%)

| Segment | Period (UTC) | Regime | Benchmark B&H | Strategy Return | MaxDD | Sharpe | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Seg 1 | 2025-01-27 to 2025-07-26 | **SIDEWAYS** | `BTC_USDC` +18.77% | +20.11% | 6.15% | 2.50 | 7 | 11.85 |
| Seg 2 | 2025-07-26 to 2026-01-22 | **BEAR** | `BTC_USDC` -23.31% | -6.12% | 12.04% | -1.10 | 9 | 0.19 |
| Seg 3 | 2026-01-22 to 2026-07-21 | **BEAR** | `BTC_USDC` -26.88% | -1.31% | 6.92% | -0.20 | 5 | 0.66 |
| Seg 4 | 2026-07-21 to 2026-12-09 | **BEAR** | `BTC_USDC` -22.92% | +2.50% | 9.85% | 0.46 | 7 | 1.35 |

| Regime Aggregate | Segments | Avg Strategy Return | Avg Benchmark B&H | Worst MaxDD | Avg Sharpe | Total Trades |
| --- | --- | --- | --- | --- | --- | --- |
| **SIDEWAYS** | 1 | +20.11% | +18.77% | 6.15% | 2.50 | 7 |
| **BEAR** | 3 | -1.64% | -24.37% | 12.04% | -0.28 | 21 |

## 5. `minAmount` & Canary Capital Feasibility (USDC)

| Capital (USDC) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 28 | 3 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 2, 'LINK_USDC': 1} | +10.29% |
| $100 | 28 | 3 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 2, 'LINK_USDC': 1} | +10.29% |
| $150 | 28 | 1 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 1, 'LINK_USDC': 0} | +14.07% |
| $200 | 28 | 1 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 1, 'LINK_USDC': 0} | +14.07% |
| $300 | 28 | 1 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 1, 'LINK_USDC': 0} | +14.07% |
| $400 | 28 | 1 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 1, 'LINK_USDC': 0} | +14.07% |
| $500 | 28 | 1 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 1, 'LINK_USDC': 0} | +14.07% |
| $1000 | 28 | 0 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 0, 'LINK_USDC': 0} | +14.51% |
| $2500 | 28 | 0 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 0, 'LINK_USDC': 0} | +14.51% |
| $5000 | 28 | 0 | {'BTC_USDC': 0, 'ETH_USDC': 0, 'SOL_USDC': 0, 'LINK_USDC': 0} | +14.51% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdc` (zero `minAmount` skips): `$1000`.
