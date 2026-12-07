# Stage 1 Validation & Feasibility Summary

- **Generated:** 2026-12-07 22:03 UTC
- **Active Strategy:** `donchian_ema`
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
| Initial Capital | $400.00 |
| Final Net-Liquidation Equity | $454.82 |
| Total Return | +13.70% (vs. Equal-Weight B&H -38.89%) |
| CAGR | +6.15% |
| Max Drawdown | 20.63% (vs. Equal-Weight B&H 71.55%) |
| Calmar Ratio | 0.30 |
| Total Closed Trades | 176 (Open at end: 0) |
| Win Rate | 34.7% |
| Profit Factor | 1.17 |
| Expectancy | $+0.31 / trade |
| Closed PnL / Top-3 Trades / Excl. Top-3 | $+54.82 / $+88.02 / $-33.20 |
| Live Circuit-Breaker Breaches (Daily 5% / DD 15%) | 1 / 2 |
| Trades by Symbol | {'BTC_USDT': 45, 'ETH_USDT': 42, 'SOL_USDT': 40, 'LINK_USDT': 49} |
| Skipped (< minAmount) | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} |
| Skipped (Reserve) | 0 |

## 3. Parameter Sensitivity Grid (In-Sample Diagnostics: Top 5 of 72, 28 Profitable)

| Parameters | Return | Max Drawdown | Trades | Win Rate | Profit Factor |
| --- | --- | --- | --- | --- | --- |
| `ent=30, ext=10, atr=3.0, cd=3` | +13.70% | 20.63% | 176 | 34.7% | 1.17 |
| `ent=30, ext=10, atr=3.0, cd=6` | +13.48% | 20.79% | 176 | 34.7% | 1.17 |
| `ent=30, ext=10, atr=3.0, cd=0` | +11.85% | 21.19% | 178 | 34.3% | 1.15 |
| `ent=30, ext=8, atr=3.0, cd=3` | +10.16% | 19.96% | 182 | 34.6% | 1.13 |
| `ent=30, ext=8, atr=3.0, cd=6` | +9.94% | 20.12% | 182 | 34.6% | 1.13 |

## 4. True Blind Walk-Forward Optimization (Train -> Unseen Test)

| Fold | Unseen Test Period (UTC) | Train-Selected Params | Train Return | Blind OOS Return | Blind OOS MaxDD | Trades | PF |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-04-10 to 2025-07-09 | `ent=15, ext=8, atr=2.5, cd=6` | +10.89% | -2.32% | 16.26% | 39 | 0.87 |
| Fold 2 | 2025-07-09 to 2025-10-07 | `ent=30, ext=8, atr=3.0, cd=3` | -0.43% | +16.19% | 7.27% | 27 | 2.91 |
| Fold 3 | 2025-10-07 to 2026-01-05 | `ent=30, ext=15, atr=2.5, cd=6` | +23.80% | -3.48% | 5.83% | 6 | 0.00 |
| Fold 4 | 2026-01-05 to 2026-04-05 | `ent=30, ext=15, atr=2.5, cd=3` | +17.51% | -8.12% | 9.47% | 18 | 0.16 |
| Fold 5 | 2026-04-05 to 2026-07-04 | `ent=20, ext=8, atr=3.0, cd=0` | -5.71% | -7.57% | 10.02% | 23 | 0.29 |
| Fold 6 | 2026-07-04 to 2026-10-02 | `ent=30, ext=10, atr=3.0, cd=0` | -9.92% | +4.88% | 9.66% | 30 | 1.43 |

**Blind Walk-Forward Compounded OOS Return:** `-2.42%` (exposes parameter-selection overfitting risk vs. full-sample grid tuning).

## 5. Sub-$500 `minAmount` & Canary Capital Feasibility

| Capital (USDT) | Trades Executed | Total Skipped (< minAmount) | Skipped Breakdown | Return |
| --- | --- | --- | --- | --- |
| $50 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.69% |
| $100 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.70% |
| $150 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.70% |
| $200 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.71% |
| $300 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.71% |
| $400 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.70% |
| $450 | 176 | 0 | {'BTC_USDT': 0, 'ETH_USDT': 0, 'SOL_USDT': 0, 'LINK_USDT': 0} | +13.71% |

**Conclusion:** Recommended minimum Stage 3 Canary `max_capital_override_usdt` (zero `minAmount` skips): `$50`.
