# Trading Strategy Comparison Report

- **Generated:** 2026-12-08 12:29 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2024-10-12 11:00 UTC to 2026-12-08 00:00 UTC (18878 bars, common warmup=801, candle gaps=0)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Equal-Weight Buy & Hold Benchmark:** Return `-40.07%`, MaxDD `71.78%`
- **Seed Capital:** `$400.00` USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, MaxPos `3`, MaxOpenRisk `2.50%`, DD Halt `20%`, ATR `14` x `3.0`, Cooldown `3` bars, LeaderGate `BTC_USDT Regime`
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, `custom` was designed via Train-only analysis and validated on the untouched 30% Holdout, and `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, and `ichimoku` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/strategy_backtest_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `custom` | **100.0** | +18.25% | +8.10% | 10.88% | 0.74 | 54 | 38.9% | 1.83 | $+73.01 | $+8.71 | 0/0 | +2.79% (4/6) |
| 2 | `donchian_ema` | **65.6** | +17.74% | +7.88% | 14.38% | 0.55 | 209 | 34.4% | 1.20 | $+70.96 | $-40.19 | 0/0 | +2.19% (2/6) |
| 3 | `keltner_breakout` | **17.4** | +0.08% | +0.04% | 18.74% | 0.00 | 220 | 30.9% | 1.00 | $+0.31 | $-98.05 | 0/0 | +0.99% (2/6) |
| 4 | `supertrend_rsi` | **12.3** | +1.58% | +0.73% | 20.87% | 0.03 | 130 | 33.8% | 1.03 | $+6.30 | $-78.04 | 0/1 | -0.30% (2/6) |
| 5 | `ichimoku` | **9.5** | -4.24% | -1.99% | 22.09% | -0.09 | 214 | 28.5% | 0.93 | $-16.97 | $-91.40 | 0/1 | +0.40% (3/6) |
| 6 | `dual_ema_adx` | **8.0** | -0.73% | -0.34% | 14.84% | -0.02 | 87 | 35.6% | 0.98 | $-2.92 | $-44.27 | 0/0 | -0.14% (2/6) |
| B&H | `equal_weight_buy_hold` | N/A | -40.07% | N/A | 71.78% | N/A | 4 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.20% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | +26.29% (PF 1.30) | +17.74% (PF 1.20) | +9.77% (PF 1.11) | -4.73% (PF 0.95) |
| `ichimoku` | +3.58% (PF 1.06) | -4.24% (PF 0.93) | -11.38% (PF 0.83) | -24.00% (PF 0.66) |
| `keltner_breakout` | +7.62% (PF 1.09) | +0.08% (PF 1.00) | -6.61% (PF 0.92) | -19.38% (PF 0.79) |
| `supertrend_rsi` | +6.49% (PF 1.11) | +1.58% (PF 1.03) | -3.03% (PF 0.95) | -11.47% (PF 0.83) |
| `dual_ema_adx` | +2.61% (PF 1.08) | -0.73% (PF 0.98) | -3.87% (PF 0.89) | -9.69% (PF 0.75) |
| `custom` | +20.48% (PF 1.97) | +18.25% (PF 1.83) | +15.90% (PF 1.69) | +7.31% (PF 1.29) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` | `custom` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-04-10 to 2025-07-09 | -1.51% (DD 11.9%, 37t) | +3.16% (DD 9.2%, 30t) | -3.01% (DD 12.3%, 40t) | +2.43% (DD 10.7%, 20t) | +0.65% (DD 6.4%, 13t) | +10.27% (DD 4.6%, 5t) |
| Fold 2 | 2025-07-09 to 2025-10-07 | +19.23% (DD 7.7%, 30t) | +9.03% (DD 8.0%, 23t) | +18.27% (DD 5.7%, 26t) | -1.68% (DD 7.2%, 17t) | +6.10% (DD 4.6%, 10t) | +2.66% (DD 8.2%, 9t) |
| Fold 3 | 2025-10-07 to 2026-01-05 | -3.01% (DD 4.7%, 5t) | -6.90% (DD 9.0%, 14t) | -1.74% (DD 3.6%, 4t) | -0.15% (DD 1.0%, 1t) | -1.29% (DD 1.5%, 1t) | +0.54% (DD 0.3%, 0t) |
| Fold 4 | 2026-01-05 to 2026-04-05 | -4.75% (DD 7.7%, 17t) | -5.61% (DD 7.9%, 26t) | -4.80% (DD 6.9%, 14t) | -5.13% (DD 5.5%, 11t) | -2.50% (DD 3.4%, 7t) | -3.20% (DD 4.6%, 5t) |
| Fold 5 | 2026-04-05 to 2026-07-04 | -1.33% (DD 6.2%, 20t) | -3.89% (DD 5.8%, 27t) | -6.87% (DD 8.5%, 26t) | -4.22% (DD 5.6%, 15t) | -1.13% (DD 3.8%, 11t) | -0.91% (DD 5.3%, 7t) |
| Fold 6 | 2026-07-04 to 2026-10-02 | +4.50% (DD 10.4%, 41t) | +6.61% (DD 4.7%, 30t) | +4.11% (DD 10.6%, 37t) | +6.97% (DD 7.9%, 19t) | -2.64% (DD 6.3%, 17t) | +7.39% (DD 2.8%, 5t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 100.0 | -1.22% | 21.46% | -0.03 | 186 | 33.9% | 0.98 | $-72.63 | +0.64% (3/6) |
| 2 | `ichimoku:classic_relaxed_kumo` | 94.3 | -3.51% | 29.94% | -0.05 | 221 | 31.2% | 0.96 | $-90.17 | +0.50% (3/6) |
| 3 | `ichimoku:crypto_strict_kijun` | 89.1 | -4.24% | 22.09% | -0.09 | 214 | 28.5% | 0.93 | $-91.40 | +0.40% (3/6) |
| 4 | `ichimoku:crypto_relaxed_kijun` | 29.2 | -19.42% | 29.69% | -0.32 | 331 | 21.1% | 0.76 | $-150.59 | -2.05% (2/6) |
| 5 | `ichimoku:classic_relaxed_kijun` | 9.4 | -30.26% | 46.15% | -0.33 | 428 | 22.0% | 0.71 | $-178.90 | -3.60% (2/6) |
| 6 | `ichimoku:classic_strict_kijun` | 0.0 | -31.49% | 41.23% | -0.39 | 364 | 21.4% | 0.65 | $-175.92 | -3.83% (2/6) |

## 5. Decision Summary

- **Highest-Scoring Configured Strategy:** `custom` (Score `100.0/100`, Return `+18.25%`, MaxDD `10.88%`, PF `1.83`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 4 pairs returned `-40.07%` with `71.78%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
