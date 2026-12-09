# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-09 13:36 UTC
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

## 3. `minAmount` & Canary Capital Feasibility (USDT)

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 47 | 3 | {'BTC_USDT': 0, 'ETH_USDT': 1, 'SOL_USDT': 1, 'LINK_USDT': 1} | +28.39% |
| $100 | 49 | 1 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 1, 'LINK_USDT': 0} | +28.27% |
| $150 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.36% |
| $200 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $300 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $400 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |
| $450 | 50 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +28.35% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$150`.
