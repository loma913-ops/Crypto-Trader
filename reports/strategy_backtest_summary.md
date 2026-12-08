# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-08 01:14 UTC
- **Active Strategy:** `supertrend_rsi`
- **Timeframe:** `HOUR_1` (3600s)
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Data Window:** 2024-09-17 10:00 UTC to 2026-12-08 00:00 UTC (19479 evaluated `HOUR_1` bars; gaps detected: `0`)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Stop/Cooldown Config:** ATR `14` x `3.0`, Cooldown `3` bars
- **Active Risk Config:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`

## 1. Live Poloniex Market Rules & Buy-and-Hold Benchmark

| Symbol | State | Price Scale | Quantity Scale | Min Amount | Window B&H Return | Window B&H MaxDD |
| --- | --- | --- | --- | --- | --- | --- |
| `BTC_USDT` | NORMAL | 2 | 6 | 1 USDT | -20.23% | 67.18% |
| `ETH_USDT` | NORMAL | 2 | 6 | 1 USDT | -38.00% | 73.94% |
| `SOL_USDT` | NORMAL | 3 | 6 | 1 USDT | -55.48% | 81.28% |
| `LINK_USDT` | NORMAL | 4 | 5 | 1 USDT | -30.52% | 77.02% |
| **Equal-Weight Basket** | N/A | N/A | N/A | N/A | **-36.05%** | **71.82%** |

## 2. Baseline Backtest (Sub-$500 Seed)

| Metric | Value |
| --- | --- |
| Initial Capital | $400.00 |
| Final Net-Liquidation Equity | $167.81 |
| Total Return | -58.05% (vs. Equal-Weight B&H -36.05%) |
| CAGR | -32.36% |
| Max Drawdown | 59.82% (vs. Equal-Weight B&H 71.82%) |
| Calmar Ratio | -0.54 |
| Total Closed Trades | 501 (Open at end: 0) |
| Win Rate | 27.7% |
| Profit Factor | 0.58 |
| Expectancy | $-0.46 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $-232.19 / $+42.43 / $-274.62 |
| Live Circuit-Breaker Breaches (Daily 5% / DD 15%) | 0 / 1 |
| Trades by Symbol | {'BTC_USDT': 130, 'ETH_USDT': 138, 'SOL_USDT': 117, 'LINK_USDT': 116} |
| Skipped (< minAmount) | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} |
| Skipped (Reserve) | 0 |

## 3. Sub-$500 `minAmount` & Canary Capital Feasibility

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.02% |
| $100 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.04% |
| $150 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.04% |
| $200 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.05% |
| $300 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.05% |
| $400 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.05% |
| $450 | 501 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | -58.05% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$50`.
