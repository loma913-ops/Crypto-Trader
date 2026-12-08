# Trading Strategy Comparison Report

- **Generated:** 2026-12-08 01:14 UTC
- **Timeframe:** `HOUR_1` (3600s)
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2024-09-17 10:00 UTC to 2026-12-08 00:00 UTC (19479 bars, common warmup=200, candle gaps=0)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Equal-Weight Buy & Hold Benchmark:** Return `-36.05%`, MaxDD `71.82%`
- **Seed Capital:** `$400.00` USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, ATR `14` x `3.0`, Cooldown `3` bars
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, whereas `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, and `ichimoku` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/strategy_backtest_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `keltner_breakout` | **97.0** | -59.57% | -33.47% | 65.00% | -0.51 | 664 | 25.6% | 0.66 | $-238.28 | $-302.98 | 0/1 | -9.15% (2/7) |
| 2 | `dual_ema_adx` | **85.7** | -59.23% | -33.22% | 63.95% | -0.52 | 496 | 26.6% | 0.59 | $-236.92 | $-288.26 | 0/1 | -8.23% (2/7) |
| 3 | `supertrend_rsi` | **81.8** | -58.05% | -32.36% | 59.82% | -0.54 | 501 | 27.7% | 0.58 | $-232.19 | $-274.62 | 0/1 | -8.32% (2/7) |
| 4 | `donchian_ema` | **74.4** | -66.28% | -38.69% | 68.58% | -0.56 | 780 | 26.4% | 0.62 | $-265.13 | $-306.84 | 0/1 | -10.08% (2/7) |
| 5 | `ichimoku` | **0.0** | -85.35% | -57.87% | 86.48% | -0.67 | 1124 | 19.0% | 0.55 | $-341.41 | $-393.25 | 2/1 | -19.91% (0/7) |
| B&H | `equal_weight_buy_hold` | N/A | -36.05% | N/A | 71.82% | N/A | 4 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.20% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | -52.44% (PF 0.72) | -66.28% (PF 0.62) | -76.00% (PF 0.55) | -87.76% (PF 0.43) |
| `ichimoku` | -76.00% (PF 0.62) | -85.35% (PF 0.55) | -91.03% (PF 0.48) | -96.60% (PF 0.39) |
| `keltner_breakout` | -45.63% (PF 0.75) | -59.57% (PF 0.66) | -69.86% (PF 0.59) | -83.16% (PF 0.48) |
| `supertrend_rsi` | -47.37% (PF 0.67) | -58.05% (PF 0.58) | -66.48% (PF 0.51) | -78.46% (PF 0.40) |
| `dual_ema_adx` | -49.37% (PF 0.66) | -59.23% (PF 0.59) | -67.08% (PF 0.53) | -78.45% (PF 0.43) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` |
| --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-03-16 to 2025-06-14 | -16.99% (DD 20.2%, 99t) | -20.51% (DD 20.7%, 140t) | -10.66% (DD 15.7%, 83t) | -15.24% (DD 16.5%, 75t) | -7.52% (DD 15.6%, 65t) |
| Fold 2 | 2025-06-14 to 2025-09-12 | +7.08% (DD 12.6%, 103t) | -7.60% (DD 13.2%, 133t) | +6.93% (DD 10.7%, 89t) | +3.53% (DD 11.0%, 67t) | +5.96% (DD 9.1%, 65t) |
| Fold 3 | 2025-09-12 to 2025-12-11 | -20.39% (DD 21.2%, 81t) | -25.35% (DD 26.8%, 118t) | -15.54% (DD 16.3%, 68t) | -17.65% (DD 18.5%, 49t) | -15.12% (DD 15.1%, 39t) |
| Fold 4 | 2025-12-11 to 2026-03-11 | -21.68% (DD 21.8%, 76t) | -23.75% (DD 23.6%, 88t) | -16.35% (DD 17.0%, 60t) | -13.33% (DD 14.4%, 40t) | -14.49% (DD 14.9%, 39t) |
| Fold 5 | 2026-03-11 to 2026-06-09 | -16.31% (DD 20.5%, 75t) | -29.75% (DD 29.7%, 132t) | -18.89% (DD 21.6%, 68t) | -6.89% (DD 12.1%, 51t) | -17.42% (DD 21.7%, 59t) |
| Fold 6 | 2026-06-09 to 2026-09-07 | +13.33% (DD 9.7%, 86t) | -8.20% (DD 18.5%, 135t) | +7.59% (DD 8.8%, 67t) | +4.15% (DD 10.1%, 61t) | +4.07% (DD 11.8%, 61t) |
| Fold 7 | 2026-09-07 to 2026-12-06 | -15.60% (DD 18.4%, 65t) | -24.18% (DD 24.2%, 93t) | -17.14% (DD 20.0%, 62t) | -12.82% (DD 15.8%, 44t) | -13.08% (DD 15.5%, 41t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 94.9 | -83.25% | 85.23% | -0.65 | 1046 | 22.9% | 0.63 | $-390.69 | -18.96% (0/7) |
| 2 | `ichimoku:classic_relaxed_kumo` | 89.9 | -85.35% | 87.91% | -0.66 | 1172 | 24.1% | 0.63 | $-410.47 | -18.98% (0/7) |
| 3 | `ichimoku:crypto_strict_kijun` | 77.9 | -85.35% | 86.48% | -0.67 | 1124 | 19.0% | 0.55 | $-393.25 | -19.91% (0/7) |
| 4 | `ichimoku:crypto_relaxed_kijun` | 37.2 | -93.53% | 93.88% | -0.75 | 1579 | 16.3% | 0.53 | $-422.40 | -27.99% (0/7) |
| 5 | `ichimoku:classic_strict_kijun` | 16.2 | -96.27% | 96.41% | -0.80 | 1893 | 16.8% | 0.44 | $-413.10 | -28.40% (0/7) |
| 6 | `ichimoku:classic_relaxed_kijun` | 5.2 | -97.55% | 97.65% | -0.83 | 2154 | 16.3% | 0.44 | $-429.33 | -31.50% (0/7) |

## 5. Decision Summary

- **Highest-Scoring Configured Strategy:** `keltner_breakout` (Score `97.0/100`, Return `-59.57%`, MaxDD `65.00%`, PF `0.66`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 4 pairs returned `-36.05%` with `71.82%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
