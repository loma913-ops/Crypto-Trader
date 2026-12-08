# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-08 11:47 UTC
- **Active Strategy:** `supertrend_rsi`
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Data Window:** 2024-10-12 11:00 UTC to 2026-12-08 00:00 UTC (18878 evaluated `HOUR_1` bars; gaps detected: `0`)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Stop/Cooldown Config:** ATR `14` x `3.0`, Cooldown `3` HOUR_4 bars
- **Active Risk Config:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`

## 1. Live Poloniex Market Rules & Buy-and-Hold Benchmark

| Symbol | State | Price Scale | Quantity Scale | Min Amount | Window B&H Return | Window B&H MaxDD |
| --- | --- | --- | --- | --- | --- | --- |
| `BTC_USDT` | NORMAL | 2 | 6 | 1 USDT | -25.38% | 67.18% |
| `ETH_USDT` | NORMAL | 2 | 6 | 1 USDT | -41.55% | 73.94% |
| `SOL_USDT` | NORMAL | 3 | 6 | 1 USDT | -59.77% | 81.28% |
| `LINK_USDT` | NORMAL | 4 | 5 | 1 USDT | -33.58% | 77.02% |
| **Equal-Weight Basket** | N/A | N/A | N/A | N/A | **-40.07%** | **71.78%** |

## 2. Baseline Backtest ($400.00 USDT Seed)

| Metric | Value |
| --- | --- |
| Initial Capital | $400.00 |
| Final Net-Liquidation Equity | $458.11 |
| Total Return | +14.53% (vs. Equal-Weight B&H -40.07%) |
| CAGR | +6.50% |
| Max Drawdown | 25.13% (vs. Equal-Weight B&H 71.78%) |
| Calmar Ratio | 0.26 |
| Total Closed Trades | 172 (Open at end: 0) |
| Win Rate | 36.6% |
| Profit Factor | 1.16 |
| Expectancy | $+0.34 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $+58.11 / $+96.15 / $-38.03 |
| Live Circuit-Breaker Breaches (Daily 5% / DD 15%) | 0 / 1 |
| Trades by Symbol | {'BTC_USDT': 50, 'ETH_USDT': 41, 'SOL_USDT': 37, 'LINK_USDT': 44} |
| Skipped (< minAmount) | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} |
| Skipped (Reserve) | 0 |
| Full Buy/Sell Trade Log | `reports/strategy_backtest_trades.md` |

## 3. `minAmount` & Canary Capital Feasibility (USDT)

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.51% |
| $100 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.52% |
| $150 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.53% |
| $200 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.53% |
| $300 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.52% |
| $400 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.53% |
| $450 | 172 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +14.53% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$50`.
