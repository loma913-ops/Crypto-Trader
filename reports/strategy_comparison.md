# Trading Strategy Comparison Report

- **Generated:** 2026-12-08 02:11 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s)
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2024-10-12 11:00 UTC to 2026-12-08 00:00 UTC (18878 bars, common warmup=801, candle gaps=0)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Equal-Weight Buy & Hold Benchmark:** Return `-40.07%`, MaxDD `71.78%`
- **Seed Capital:** `$400.00` USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, ATR `14` x `3.0`, Cooldown `3` bars
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, whereas `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, and `ichimoku` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/strategy_backtest_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `supertrend_rsi` | **100.0** | +14.53% | +6.50% | 25.13% | 0.26 | 172 | 36.6% | 1.16 | $+58.11 | $-38.03 | 0/1 | +1.64% (3/6) |
| 2 | `dual_ema_adx` | **46.0** | -1.78% | -0.83% | 27.90% | -0.03 | 135 | 34.8% | 0.97 | $-7.11 | $-77.21 | 0/1 | -0.56% (1/6) |
| 3 | `donchian_ema` | **42.2** | -3.52% | -1.65% | 34.73% | -0.05 | 289 | 31.8% | 0.98 | $-14.09 | $-126.62 | 0/2 | -2.11% (2/6) |
| 4 | `keltner_breakout` | **27.8** | -12.11% | -5.82% | 33.95% | -0.17 | 285 | 29.5% | 0.91 | $-48.46 | $-151.99 | 0/2 | -1.99% (2/6) |
| 5 | `ichimoku` | **5.0** | -21.64% | -10.70% | 35.61% | -0.30 | 316 | 24.4% | 0.78 | $-86.55 | $-160.59 | 0/1 | -2.82% (2/6) |
| B&H | `equal_weight_buy_hold` | N/A | -40.07% | N/A | 71.78% | N/A | 4 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.20% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | +7.15% (PF 1.05) | -3.52% (PF 0.98) | -12.92% (PF 0.91) | -28.74% (PF 0.80) |
| `ichimoku` | -12.24% (PF 0.87) | -21.64% (PF 0.78) | -29.87% (PF 0.70) | -43.34% (PF 0.58) |
| `keltner_breakout` | -2.61% (PF 0.98) | -12.11% (PF 0.91) | -20.48% (PF 0.85) | -34.51% (PF 0.74) |
| `supertrend_rsi` | +22.33% (PF 1.25) | +14.53% (PF 1.16) | +7.43% (PF 1.08) | -5.22% (PF 0.94) |
| `dual_ema_adx` | +3.34% (PF 1.05) | -1.78% (PF 0.97) | -6.50% (PF 0.91) | -15.07% (PF 0.79) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` |
| --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-04-10 to 2025-07-09 | -3.62% (DD 18.2%, 46t) | +1.10% (DD 12.1%, 35t) | -4.44% (DD 18.3%, 48t) | +2.01% (DD 14.4%, 25t) | -0.72% (DD 11.1%, 17t) |
| Fold 2 | 2025-07-09 to 2025-10-07 | +13.13% (DD 12.7%, 50t) | +12.73% (DD 10.4%, 45t) | +13.60% (DD 13.0%, 46t) | +11.67% (DD 9.1%, 25t) | +13.86% (DD 9.0%, 22t) |
| Fold 3 | 2025-10-07 to 2026-01-05 | -4.33% (DD 6.5%, 8t) | -9.90% (DD 12.0%, 22t) | -4.13% (DD 6.4%, 8t) | -0.15% (DD 1.0%, 1t) | -1.74% (DD 3.5%, 3t) |
| Fold 4 | 2026-01-05 to 2026-04-05 | -8.82% (DD 11.5%, 24t) | -11.62% (DD 13.5%, 46t) | -9.58% (DD 10.9%, 21t) | -6.84% (DD 8.2%, 13t) | -4.40% (DD 4.8%, 8t) |
| Fold 5 | 2026-04-05 to 2026-07-04 | -9.61% (DD 13.0%, 30t) | -5.99% (DD 10.2%, 33t) | -9.19% (DD 12.1%, 29t) | -3.47% (DD 8.7%, 18t) | -3.46% (DD 6.2%, 15t) |
| Fold 6 | 2026-07-04 to 2026-10-02 | +0.60% (DD 15.0%, 56t) | -3.22% (DD 13.6%, 63t) | +1.81% (DD 14.5%, 50t) | +6.61% (DD 10.4%, 34t) | -6.88% (DD 11.4%, 28t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 100.0 | -10.35% | 34.57% | -0.14 | 252 | 31.3% | 0.90 | $-117.95 | -0.61% (3/6) |
| 2 | `ichimoku:classic_relaxed_kumo` | 58.6 | -25.32% | 43.08% | -0.29 | 301 | 26.9% | 0.80 | $-166.39 | -2.39% (2/6) |
| 3 | `ichimoku:crypto_strict_kijun` | 58.1 | -21.64% | 35.61% | -0.30 | 316 | 24.4% | 0.78 | $-160.59 | -2.82% (2/6) |
| 4 | `ichimoku:classic_strict_kijun` | 27.0 | -37.63% | 48.27% | -0.41 | 508 | 23.8% | 0.71 | $-202.41 | -4.61% (2/6) |
| 5 | `ichimoku:crypto_relaxed_kijun` | 10.1 | -39.83% | 46.20% | -0.45 | 475 | 19.2% | 0.67 | $-229.15 | -5.85% (1/6) |
| 6 | `ichimoku:classic_relaxed_kijun` | 5.1 | -48.04% | 57.85% | -0.45 | 603 | 22.7% | 0.66 | $-242.64 | -7.06% (2/6) |

## 5. Decision Summary

- **Highest-Scoring Configured Strategy:** `supertrend_rsi` (Score `100.0/100`, Return `+14.53%`, MaxDD `25.13%`, PF `1.16`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 4 pairs returned `-40.07%` with `71.78%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
