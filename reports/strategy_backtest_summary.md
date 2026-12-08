# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-08 00:23 UTC
- **Active Strategy:** `supertrend_rsi`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Data Window:** 2024-10-12 08:00 UTC to 2026-12-07 16:00 UTC (4719 evaluated 4h bars; gaps detected: `0`)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Stop/Cooldown Config:** ATR `14` x `3.0`, Cooldown `3` bars
- **Active Risk Config:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`

## 1. Live Poloniex Market Rules & Buy-and-Hold Benchmark

| Symbol | State | Price Scale | Quantity Scale | Min Amount | Window B&H Return | Window B&H MaxDD |
| --- | --- | --- | --- | --- | --- | --- |
| `BTC_USDT` | NORMAL | 2 | 6 | 1 USDT | -24.02% | 66.25% |
| `ETH_USDT` | NORMAL | 2 | 6 | 1 USDT | -40.55% | 73.26% |
| `SOL_USDT` | NORMAL | 3 | 6 | 1 USDT | -59.06% | 81.16% |
| `LINK_USDT` | NORMAL | 4 | 5 | 1 USDT | -31.92% | 77.00% |
| **Equal-Weight Basket** | N/A | N/A | N/A | N/A | **-38.89%** | **71.55%** |

## 2. Baseline Backtest (Sub-$500 Seed)

| Metric | Value |
| --- | --- |
| Initial Capital | $4000.00 |
| Final Net-Liquidation Equity | $4217.01 |
| Total Return | +5.43% (vs. Equal-Weight B&H -38.89%) |
| CAGR | +2.48% |
| Max Drawdown | 17.86% (vs. Equal-Weight B&H 71.55%) |
| Calmar Ratio | 0.14 |
| Total Closed Trades | 109 (Open at end: 0) |
| Win Rate | 34.9% |
| Profit Factor | 1.10 |
| Expectancy | $+1.99 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $+217.01 / $+697.17 / $-480.16 |
| Live Circuit-Breaker Breaches (Daily 5% / DD 15%) | 0 / 1 |
| Trades by Symbol | {'BTC_USDT': 34, 'ETH_USDT': 25, 'SOL_USDT': 22, 'LINK_USDT': 28} |
| Skipped (< minAmount) | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} |
| Skipped (Reserve) | 0 |

## 3. Sub-$500 `minAmount` & Canary Capital Feasibility

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.46% |
| $100 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.43% |
| $150 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.43% |
| $200 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.43% |
| $300 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.43% |
| $400 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.43% |
| $450 | 109 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +5.43% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$50`.
