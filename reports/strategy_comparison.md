# Trading Strategy Comparison Report

- **Generated:** 2026-12-10 16:48 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2025-01-27 07:00 UTC to 2026-12-09 17:00 UTC (16355 bars, common warmup=1003, candle gaps=0)
- **Watchlist:** BTC_USDC, ETH_USDC, SOL_USDC, LINK_USDC
- **Equal-Weight Buy & Hold Benchmark:** Return `-60.14%`, MaxDD `71.98%`
- **Seed Capital:** `$400.00` USDC
- **Cost Assumptions:** Taker fee `0.80%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `2.00%`, Max Asset `35%`, Min Reserve `10%`, MaxPos `3`, MaxOpenRisk `4.50%`, DD Halt `25%`, ATR `14` x `3.0`, Cooldown `3` bars, LeaderGate `BTC_USDC Regime`
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, `custom` was designed via Train-only analysis and validated on the untouched 30% Holdout, and `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, `ichimoku`, and `parabolic_sar` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/strategy_backtest_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Sharpe | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `custom` | **100.0** | +14.07% | +7.31% | 14.09% | 0.52 | 0.59 | 28 | 39.3% | 1.61 | $+56.27 | $-41.09 | 0/0 | +0.67% (3/5) |
| 2 | `dual_ema_adx` | **30.8** | -27.21% | -15.65% | 33.93% | -0.46 | -0.93 | 69 | 27.5% | 0.49 | $-108.83 | $-160.00 | 0/1 | -6.24% (0/5) |
| 3 | `supertrend_rsi` | **20.4** | -42.99% | -26.01% | 47.43% | -0.55 | -1.22 | 105 | 22.9% | 0.52 | $-171.96 | $-267.67 | 0/1 | -9.98% (0/5) |
| 4 | `ichimoku` | **10.0** | -54.13% | -34.15% | 55.67% | -0.61 | -1.55 | 184 | 20.7% | 0.46 | $-216.53 | $-305.82 | 0/1 | -13.99% (0/5) |
| 5 | `donchian_ema` | **7.9** | -61.11% | -39.73% | 61.27% | -0.65 | -1.74 | 185 | 25.4% | 0.47 | $-244.46 | $-321.42 | 0/1 | -13.65% (0/5) |
| 6 | `keltner_breakout` | **6.4** | -65.46% | -43.44% | 65.60% | -0.66 | -1.94 | 199 | 21.6% | 0.45 | $-261.85 | $-336.82 | 0/1 | -13.33% (0/5) |
| 7 | `parabolic_sar` | **0.0** | -71.57% | -49.04% | 72.23% | -0.68 | -2.62 | 229 | 18.8% | 0.40 | $-286.28 | $-359.68 | 0/1 | -16.14% (0/5) |
| B&H | `equal_weight_buy_hold` | N/A | -60.14% | N/A | 71.98% | N/A | N/A | 4 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.80% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | -56.90% (PF 0.51) | -61.11% (PF 0.47) | -64.98% (PF 0.44) | -71.40% (PF 0.39) |
| `ichimoku` | -48.92% (PF 0.50) | -54.13% (PF 0.46) | -58.81% (PF 0.42) | -66.73% (PF 0.36) |
| `keltner_breakout` | -61.41% (PF 0.48) | -65.46% (PF 0.45) | -69.47% (PF 0.41) | -75.51% (PF 0.36) |
| `supertrend_rsi` | -39.44% (PF 0.55) | -42.99% (PF 0.52) | -46.32% (PF 0.49) | -52.27% (PF 0.43) |
| `dual_ema_adx` | -24.18% (PF 0.53) | -27.21% (PF 0.49) | -30.08% (PF 0.45) | -35.45% (PF 0.38) |
| `custom` | +16.18% (PF 1.72) | +14.07% (PF 1.61) | +10.34% (PF 1.43) | +6.74% (PF 1.26) |
| `parabolic_sar` | -67.41% (PF 0.43) | -71.57% (PF 0.40) | -75.17% (PF 0.37) | -81.03% (PF 0.31) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` | `custom` | `parabolic_sar` |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-07-26 to 2025-10-24 | -8.72% (DD 15.0%, 29t) | -17.04% (DD 17.3%, 22t) | -3.94% (DD 14.5%, 29t) | -17.18% (DD 17.2%, 18t) | -6.38% (DD 9.0%, 11t) | -6.12% (DD 12.0%, 9t) | -16.98% (DD 21.3%, 39t) |
| Fold 2 | 2025-10-24 to 2026-01-22 | -8.38% (DD 9.2%, 12t) | -16.73% (DD 16.7%, 20t) | -9.89% (DD 10.5%, 13t) | -9.61% (DD 9.6%, 9t) | -6.57% (DD 7.0%, 6t) | +0.00% (DD 0.0%, 0t) | -6.29% (DD 7.5%, 14t) |
| Fold 3 | 2026-01-22 to 2026-04-22 | -12.90% (DD 16.0%, 17t) | -16.98% (DD 20.6%, 36t) | -18.98% (DD 19.6%, 19t) | -12.63% (DD 17.7%, 12t) | -8.42% (DD 14.1%, 11t) | +1.39% (DD 5.2%, 0t) | -12.18% (DD 14.7%, 16t) |
| Fold 4 | 2026-04-22 to 2026-07-21 | -19.86% (DD 22.0%, 23t) | -9.19% (DD 12.8%, 19t) | -19.16% (DD 21.4%, 25t) | -8.90% (DD 8.9%, 11t) | -4.81% (DD 8.5%, 8t) | +1.06% (DD 4.6%, 3t) | -21.03% (DD 22.3%, 27t) |
| Fold 5 | 2026-07-21 to 2026-10-19 | -18.37% (DD 28.4%, 46t) | -10.03% (DD 19.2%, 40t) | -14.67% (DD 24.5%, 44t) | -1.59% (DD 20.0%, 21t) | -5.01% (DD 14.7%, 13t) | +7.00% (DD 5.9%, 5t) | -24.20% (DD 32.6%, 52t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Sharpe | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 90.0 | -48.89% | 53.72% | -0.56 | -1.22 | 156 | 25.6% | 0.49 | $-265.26 | -12.01% (0/5) |
| 2 | `ichimoku:crypto_strict_kijun` | 74.9 | -54.13% | 55.67% | -0.61 | -1.55 | 184 | 20.7% | 0.46 | $-305.82 | -13.99% (0/5) |
| 3 | `ichimoku:classic_relaxed_kumo` | 70.8 | -67.17% | 69.45% | -0.65 | -1.89 | 203 | 19.2% | 0.44 | $-346.94 | -14.57% (1/5) |
| 4 | `ichimoku:crypto_relaxed_kijun` | 30.9 | -75.15% | 75.15% | -0.70 | -2.53 | 289 | 14.5% | 0.36 | $-384.09 | -22.29% (0/5) |
| 5 | `ichimoku:classic_strict_kijun` | 9.7 | -85.12% | 85.12% | -0.75 | -3.59 | 309 | 11.7% | 0.24 | $-389.05 | -22.04% (0/5) |
| 6 | `ichimoku:classic_relaxed_kijun` | 0.0 | -89.16% | 89.19% | -0.78 | -3.88 | 371 | 10.8% | 0.23 | $-404.94 | -24.25% (0/5) |

## 5. Decision Summary

- **Highest-Scoring Configured Strategy:** `custom` (Score `100.0/100`, Return `+14.07%`, MaxDD `14.09%`, Sharpe `0.59`, PF `1.61`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 4 pairs returned `-60.14%` with `71.98%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
