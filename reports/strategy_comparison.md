# Trading Strategy Comparison Report

- **Generated:** 2026-12-09 14:56 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2019-02-18 19:00 UTC to 2026-12-09 13:00 UTC (68359 bars, common warmup=801, candle gaps=20)
- **Watchlist:** BTC_USDC, ETH_USDC, LINK_USDC
- **Equal-Weight Buy & Hold Benchmark:** Return `+1180.51%`, MaxDD `85.25%`
- **Seed Capital:** `$400.00` USDC
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, MaxPos `3`, MaxOpenRisk `2.50%`, DD Halt `20%`, ATR `14` x `3.0`, Cooldown `3` bars, LeaderGate `BTC_USDC Regime`
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, `custom` was designed via Train-only analysis and validated on the untouched 30% Holdout, and `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, `ichimoku`, and `parabolic_sar` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/strategy_backtest_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Sharpe | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `custom` | **90.3** | +89.48% | +8.54% | 9.00% | 0.95 | 1.01 | 148 | 42.6% | 1.78 | $+357.92 | $+261.64 | 0/0 | +1.71% (16/29) |
| 2 | `dual_ema_adx` | **78.7** | +113.89% | +10.24% | 16.56% | 0.62 | 0.93 | 280 | 36.8% | 1.54 | $+455.57 | $+218.32 | 0/0 | +1.95% (14/29) |
| 3 | `keltner_breakout` | **73.3** | +123.38% | +10.86% | 21.58% | 0.50 | 0.74 | 728 | 33.2% | 1.25 | $+493.53 | $+246.12 | 0/2 | +2.43% (14/29) |
| 4 | `supertrend_rsi` | **68.1** | +111.41% | +10.08% | 18.58% | 0.54 | 0.78 | 401 | 37.2% | 1.37 | $+445.65 | $+181.67 | 0/0 | +2.08% (11/29) |
| 5 | `donchian_ema` | **64.5** | +102.09% | +9.44% | 21.44% | 0.44 | 0.64 | 745 | 34.4% | 1.22 | $+408.35 | $+189.00 | 0/2 | +2.19% (13/29) |
| 6 | `ichimoku` | **53.0** | +84.59% | +8.18% | 21.88% | 0.37 | 0.62 | 685 | 28.2% | 1.22 | $+338.36 | $+131.05 | 0/2 | +1.52% (11/29) |
| 7 | `parabolic_sar` | **0.0** | -23.84% | -3.43% | 42.29% | -0.08 | -0.18 | 978 | 34.4% | 0.93 | $-95.37 | $-173.97 | 0/1 | -1.27% (10/29) |
| B&H | `equal_weight_buy_hold` | N/A | +1180.51% | N/A | 85.25% | N/A | N/A | 3 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.20% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | +153.60% (PF 1.31) | +102.09% (PF 1.22) | +61.32% (PF 1.14) | +3.62% (PF 1.01) |
| `ichimoku` | +128.82% (PF 1.32) | +84.59% (PF 1.22) | +49.35% (PF 1.13) | -1.32% (PF 1.00) |
| `keltner_breakout` | +179.80% (PF 1.34) | +123.38% (PF 1.25) | +78.69% (PF 1.17) | +15.11% (PF 1.04) |
| `supertrend_rsi` | +141.58% (PF 1.45) | +111.41% (PF 1.37) | +85.50% (PF 1.29) | +43.57% (PF 1.16) |
| `dual_ema_adx` | +139.08% (PF 1.65) | +113.89% (PF 1.54) | +93.43% (PF 1.45) | +59.49% (PF 1.29) |
| `custom` | +100.04% (PF 1.88) | +89.48% (PF 1.78) | +79.91% (PF 1.72) | +62.50% (PF 1.56) |
| `parabolic_sar` | +8.20% (PF 1.02) | -23.84% (PF 0.93) | -46.49% (PF 0.85) | -72.75% (PF 0.73) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` | `custom` | `parabolic_sar` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2019-08-18 to 2019-11-16 | -0.41% (DD 3.1%, 6t) | -1.95% (DD 2.4%, 9t) | -2.76% (DD 5.9%, 12t) | -3.99% (DD 4.1%, 5t) | -2.75% (DD 3.8%, 5t) | -2.01% (DD 2.0%, 2t) | -7.74% (DD 8.1%, 16t) |
| Fold 2 | 2019-11-16 to 2020-02-14 | +15.53% (DD 3.9%, 15t) | +23.10% (DD 5.3%, 13t) | +16.75% (DD 4.0%, 13t) | +18.57% (DD 2.6%, 6t) | +14.50% (DD 4.4%, 6t) | +12.75% (DD 2.6%, 4t) | +5.27% (DD 5.3%, 30t) |
| Fold 3 | 2020-02-15 to 2020-05-15 | -2.60% (DD 7.1%, 24t) | -2.00% (DD 7.2%, 24t) | -1.45% (DD 6.0%, 25t) | -1.59% (DD 4.9%, 9t) | +1.82% (DD 3.3%, 5t) | +0.14% (DD 2.3%, 2t) | +2.77% (DD 6.6%, 23t) |
| Fold 4 | 2020-05-15 to 2020-08-13 | +22.31% (DD 7.8%, 32t) | +20.57% (DD 4.6%, 17t) | +20.28% (DD 7.4%, 29t) | +17.41% (DD 5.7%, 14t) | +18.04% (DD 4.7%, 6t) | -3.29% (DD 4.6%, 4t) | +5.40% (DD 7.5%, 40t) |
| Fold 5 | 2020-08-13 to 2020-11-11 | -4.00% (DD 7.1%, 31t) | +3.08% (DD 4.1%, 20t) | -1.22% (DD 5.3%, 28t) | +2.61% (DD 4.5%, 14t) | +4.33% (DD 3.1%, 8t) | +7.78% (DD 2.8%, 3t) | -3.98% (DD 9.0%, 39t) |
| Fold 6 | 2020-11-11 to 2021-02-09 | +11.24% (DD 6.2%, 42t) | +8.79% (DD 7.5%, 38t) | +11.19% (DD 5.2%, 38t) | +7.95% (DD 8.1%, 29t) | +3.85% (DD 5.6%, 11t) | +7.68% (DD 4.0%, 8t) | +9.47% (DD 7.5%, 51t) |
| Fold 7 | 2021-02-09 to 2021-05-10 | +6.65% (DD 5.3%, 30t) | -2.17% (DD 8.1%, 33t) | +8.73% (DD 5.1%, 29t) | +4.91% (DD 5.7%, 19t) | -1.45% (DD 6.4%, 13t) | -0.77% (DD 2.7%, 2t) | -4.20% (DD 6.3%, 53t) |
| Fold 8 | 2021-05-11 to 2021-08-08 | +3.44% (DD 3.3%, 9t) | +2.94% (DD 3.1%, 9t) | +4.14% (DD 2.9%, 7t) | +0.53% (DD 3.1%, 5t) | +2.95% (DD 2.7%, 3t) | +2.75% (DD 2.0%, 2t) | +3.02% (DD 4.1%, 13t) |
| Fold 9 | 2021-08-09 to 2021-11-07 | -4.72% (DD 8.0%, 42t) | +1.19% (DD 5.9%, 28t) | -0.42% (DD 6.4%, 38t) | -1.10% (DD 6.2%, 21t) | +0.74% (DD 3.5%, 9t) | +1.68% (DD 3.0%, 6t) | -5.83% (DD 7.9%, 51t) |
| Fold 10 | 2021-11-07 to 2022-02-05 | -3.05% (DD 6.5%, 8t) | -3.13% (DD 6.3%, 13t) | -2.71% (DD 6.5%, 7t) | -0.57% (DD 2.7%, 4t) | -2.82% (DD 4.8%, 4t) | +0.00% (DD 0.0%, 0t) | -2.14% (DD 5.5%, 8t) |
| Fold 11 | 2022-02-05 to 2022-05-06 | -1.37% (DD 5.0%, 18t) | +0.44% (DD 5.1%, 12t) | -0.34% (DD 4.9%, 17t) | -0.24% (DD 4.7%, 9t) | -2.97% (DD 5.8%, 12t) | -3.17% (DD 3.7%, 5t) | -0.79% (DD 4.5%, 24t) |
| Fold 12 | 2022-05-06 to 2022-08-04 | -1.09% (DD 5.0%, 10t) | -6.17% (DD 6.5%, 19t) | +0.86% (DD 2.6%, 7t) | -1.93% (DD 3.2%, 6t) | -2.41% (DD 4.0%, 6t) | -1.50% (DD 2.6%, 2t) | -2.21% (DD 4.3%, 10t) |
| Fold 13 | 2022-08-04 to 2022-11-02 | -0.72% (DD 7.4%, 16t) | -2.22% (DD 5.4%, 13t) | +0.48% (DD 8.6%, 15t) | -3.16% (DD 5.3%, 6t) | -4.44% (DD 5.0%, 6t) | -3.66% (DD 3.9%, 3t) | -5.43% (DD 6.6%, 23t) |
| Fold 14 | 2022-11-02 to 2023-01-31 | +13.69% (DD 4.1%, 11t) | +5.28% (DD 8.6%, 30t) | +9.11% (DD 3.7%, 15t) | -2.24% (DD 4.0%, 11t) | +11.86% (DD 3.9%, 7t) | +6.72% (DD 1.4%, 2t) | +2.32% (DD 3.6%, 22t) |
| Fold 15 | 2023-01-31 to 2023-05-01 | -11.77% (DD 13.5%, 41t) | -3.49% (DD 5.6%, 32t) | -9.59% (DD 10.9%, 45t) | -2.32% (DD 5.5%, 19t) | -3.87% (DD 5.0%, 14t) | +1.90% (DD 4.0%, 7t) | -11.79% (DD 15.5%, 47t) |
| Fold 16 | 2023-05-01 to 2023-07-30 | -2.18% (DD 7.5%, 20t) | -7.38% (DD 8.4%, 17t) | -5.90% (DD 9.5%, 27t) | -1.83% (DD 4.5%, 10t) | -1.93% (DD 4.1%, 6t) | -0.91% (DD 2.0%, 3t) | -6.77% (DD 8.9%, 26t) |
| Fold 17 | 2023-07-30 to 2023-10-28 | +7.82% (DD 6.4%, 17t) | +12.17% (DD 3.8%, 13t) | +11.52% (DD 4.3%, 15t) | +11.84% (DD 4.3%, 6t) | +13.85% (DD 3.3%, 9t) | +9.61% (DD 2.8%, 5t) | +6.80% (DD 5.8%, 20t) |
| Fold 18 | 2023-10-28 to 2024-01-26 | -0.73% (DD 8.2%, 36t) | -0.23% (DD 7.1%, 27t) | -2.33% (DD 7.6%, 38t) | -2.36% (DD 8.9%, 18t) | +0.55% (DD 5.5%, 12t) | +0.99% (DD 5.4%, 6t) | -2.07% (DD 7.7%, 49t) |
| Fold 19 | 2024-01-26 to 2024-04-25 | +10.25% (DD 9.3%, 31t) | +9.44% (DD 6.4%, 19t) | +12.52% (DD 6.1%, 26t) | +14.77% (DD 7.3%, 21t) | +9.36% (DD 5.7%, 13t) | +3.40% (DD 4.9%, 9t) | -0.15% (DD 6.9%, 43t) |
| Fold 20 | 2024-04-25 to 2024-07-24 | -3.45% (DD 6.0%, 20t) | -0.68% (DD 6.6%, 24t) | -0.82% (DD 7.4%, 19t) | -4.46% (DD 6.5%, 10t) | +4.02% (DD 3.2%, 5t) | +3.32% (DD 4.0%, 6t) | +0.52% (DD 6.5%, 26t) |
| Fold 21 | 2024-07-24 to 2024-10-22 | +0.30% (DD 3.9%, 18t) | -0.69% (DD 5.5%, 23t) | +1.04% (DD 3.8%, 17t) | -1.52% (DD 5.6%, 11t) | -1.73% (DD 4.1%, 9t) | -1.34% (DD 3.1%, 3t) | -3.39% (DD 5.3%, 27t) |
| Fold 22 | 2024-10-22 to 2025-01-20 | +10.27% (DD 3.6%, 32t) | -0.86% (DD 6.0%, 32t) | +10.93% (DD 3.7%, 31t) | +8.87% (DD 3.7%, 20t) | +0.19% (DD 6.7%, 15t) | +5.07% (DD 3.2%, 5t) | +5.11% (DD 6.2%, 48t) |
| Fold 23 | 2025-01-20 to 2025-04-20 | -7.99% (DD 8.0%, 11t) | -5.26% (DD 5.6%, 7t) | -9.43% (DD 9.4%, 13t) | -6.26% (DD 6.7%, 7t) | -1.83% (DD 2.3%, 2t) | -1.14% (DD 1.1%, 1t) | -3.15% (DD 3.3%, 9t) |
| Fold 24 | 2025-04-20 to 2025-07-19 | +15.21% (DD 11.8%, 33t) | +16.01% (DD 8.1%, 28t) | +9.00% (DD 12.1%, 38t) | +15.22% (DD 10.7%, 22t) | +5.86% (DD 5.4%, 12t) | +4.46% (DD 3.3%, 4t) | +3.33% (DD 12.0%, 54t) |
| Fold 25 | 2025-07-19 to 2025-10-17 | -0.05% (DD 6.0%, 29t) | -5.80% (DD 7.1%, 20t) | -2.20% (DD 6.1%, 27t) | -3.93% (DD 5.8%, 13t) | -2.12% (DD 3.5%, 8t) | -2.79% (DD 4.5%, 8t) | -2.44% (DD 10.0%, 36t) |
| Fold 26 | 2025-10-17 to 2026-01-15 | +0.98% (DD 3.5%, 6t) | -5.62% (DD 6.0%, 15t) | -0.23% (DD 3.5%, 7t) | -0.89% (DD 2.2%, 3t) | -3.36% (DD 3.6%, 5t) | -1.36% (DD 1.7%, 2t) | -1.47% (DD 3.7%, 12t) |
| Fold 27 | 2026-01-15 to 2026-04-15 | -5.96% (DD 7.4%, 15t) | -5.63% (DD 6.5%, 24t) | -4.67% (DD 6.2%, 14t) | -4.15% (DD 6.5%, 8t) | -0.77% (DD 5.3%, 7t) | +1.00% (DD 5.0%, 3t) | -6.62% (DD 6.4%, 15t) |
| Fold 28 | 2026-04-15 to 2026-07-14 | -9.09% (DD 10.6%, 21t) | -5.10% (DD 7.9%, 24t) | -7.48% (DD 8.8%, 20t) | -2.54% (DD 4.9%, 10t) | -2.20% (DD 4.0%, 9t) | -2.36% (DD 4.3%, 5t) | -8.17% (DD 9.4%, 27t) |
| Fold 29 | 2026-07-14 to 2026-10-12 | +5.07% (DD 11.5%, 45t) | -0.63% (DD 10.8%, 44t) | +5.64% (DD 9.1%, 40t) | +2.80% (DD 7.2%, 19t) | -0.84% (DD 4.7%, 11t) | +4.55% (DD 3.6%, 6t) | -2.61% (DD 11.4%, 48t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Sharpe | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 97.8 | +124.98% | 29.50% | 0.37 | 0.72 | 650 | 34.8% | 1.24 | $+202.32 | +2.31% (14/29) |
| 2 | `ichimoku:classic_relaxed_kumo` | 78.2 | +95.11% | 29.96% | 0.30 | 0.59 | 723 | 32.0% | 1.18 | $+107.20 | +1.72% (15/29) |
| 3 | `ichimoku:crypto_strict_kijun` | 75.0 | +84.59% | 21.88% | 0.37 | 0.62 | 685 | 28.2% | 1.22 | $+131.05 | +1.52% (11/29) |
| 4 | `ichimoku:classic_strict_kijun` | 11.6 | +12.15% | 43.85% | 0.03 | 0.17 | 1089 | 26.5% | 1.03 | $-90.95 | +0.24% (12/29) |
| 5 | `ichimoku:crypto_relaxed_kijun` | 10.9 | +18.11% | 42.22% | 0.05 | 0.21 | 1063 | 23.9% | 1.04 | $-106.52 | +0.27% (10/29) |
| 6 | `ichimoku:classic_relaxed_kijun` | 4.0 | +2.06% | 51.25% | 0.01 | 0.09 | 1278 | 25.4% | 1.00 | $-131.66 | +0.09% (12/29) |

## 5. Cross-Timeframe Robustness Matrix

| Strategy | `DAY_1` | `HOUR_4` | `MTF_4H_1H` |
| --- | --- | --- | --- |
| `donchian_ema` | +27.74% (DD 8.1%, S 0.56, 90t) | +139.91% (DD 13.0%, S 0.92, 476t) | +102.09% (DD 21.4%, S 0.64, 745t) |
| `ichimoku` | +29.04% (DD 9.1%, S 0.58, 102t) | +99.22% (DD 20.7%, S 0.69, 645t) | +84.59% (DD 21.9%, S 0.62, 685t) |
| `keltner_breakout` | +38.95% (DD 7.4%, S 0.73, 79t) | +157.53% (DD 18.1%, S 1.01, 415t) | +123.38% (DD 21.6%, S 0.74, 728t) |
| `supertrend_rsi` | +22.39% (DD 9.0%, S 0.62, 43t) | +57.08% (DD 19.3%, S 0.60, 238t) | +111.41% (DD 18.6%, S 0.78, 401t) |
| `dual_ema_adx` | +25.56% (DD 6.8%, S 0.67, 40t) | +93.47% (DD 15.1%, S 0.89, 223t) | +113.89% (DD 16.6%, S 0.93, 280t) |
| `custom` | +20.34% (DD 6.8%, S 0.66, 26t) | +51.32% (DD 11.6%, S 0.73, 135t) | +89.48% (DD 9.0%, S 1.01, 148t) |
| `parabolic_sar` | +29.28% (DD 11.9%, S 0.57, 138t) | -15.25% (DD 42.6%, S -0.10, 730t) | -23.84% (DD 42.3%, S -0.18, 978t) |

## 6. Decision Summary

- **Highest-Scoring Configured Strategy:** `custom` (Score `90.3/100`, Return `+89.48%`, MaxDD `9.00%`, Sharpe `1.01`, PF `1.78`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 3 pairs returned `+1180.51%` with `85.25%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
