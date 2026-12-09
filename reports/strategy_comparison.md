# Trading Strategy Comparison Report

- **Generated:** 2026-12-09 13:00 UTC
- **Timeframe:** MTF Regime `HOUR_4` (14400s) -> Entry `HOUR_1` (3600s), regime_bar_entry=`true`
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2024-09-18 21:00 UTC to 2026-12-09 11:00 UTC (19479 bars, common warmup=200, candle gaps=0)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Equal-Weight Buy & Hold Benchmark:** Return `-35.54%`, MaxDD `71.88%`
- **Seed Capital:** `$400.00` USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, MaxPos `3`, MaxOpenRisk `2.50%`, DD Halt `20%`, ATR `14` x `3.0`, Cooldown `3` bars, LeaderGate `BTC_USDT Regime`
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, `custom` was designed via Train-only analysis and validated on the untouched 30% Holdout, and `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, and `ichimoku` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/strategy_backtest_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `custom` | **100.0** | +17.16% | +7.39% | 10.88% | 0.68 | 56 | 39.3% | 1.74 | $+68.64 | $+4.94 | 0/0 | +1.77% (4/7) |
| 2 | `donchian_ema` | **64.3** | +17.01% | +7.33% | 14.38% | 0.51 | 218 | 34.9% | 1.19 | $+68.06 | $-42.40 | 0/0 | +0.92% (2/7) |
| 3 | `supertrend_rsi` | **25.1** | +0.75% | +0.34% | 20.87% | 0.02 | 135 | 34.1% | 1.01 | $+3.01 | $-80.65 | 0/1 | +0.28% (3/7) |
| 4 | `ichimoku` | **11.9** | -4.14% | -1.89% | 22.09% | -0.09 | 221 | 29.0% | 0.94 | $-16.58 | $-91.08 | 0/1 | -0.02% (3/7) |
| 5 | `keltner_breakout` | **10.1** | +0.40% | +0.18% | 18.74% | 0.01 | 229 | 31.4% | 1.00 | $+1.59 | $-97.08 | 0/0 | -0.97% (2/7) |
| 6 | `dual_ema_adx` | **6.1** | -1.47% | -0.67% | 14.84% | -0.04 | 92 | 35.9% | 0.96 | $-5.90 | $-46.95 | 0/0 | -0.82% (2/7) |
| B&H | `equal_weight_buy_hold` | N/A | -35.54% | N/A | 71.88% | N/A | 4 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.20% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | +25.98% (PF 1.29) | +17.01% (PF 1.19) | +8.71% (PF 1.09) | -6.33% (PF 0.93) |
| `ichimoku` | +4.00% (PF 1.06) | -4.14% (PF 0.94) | -11.55% (PF 0.83) | -24.59% (PF 0.66) |
| `keltner_breakout` | +8.31% (PF 1.10) | +0.40% (PF 1.00) | -6.60% (PF 0.93) | -19.93% (PF 0.79) |
| `supertrend_rsi` | +5.82% (PF 1.09) | +0.75% (PF 1.01) | -4.00% (PF 0.94) | -12.70% (PF 0.81) |
| `dual_ema_adx` | +2.01% (PF 1.06) | -1.47% (PF 0.96) | -4.75% (PF 0.87) | -10.80% (PF 0.73) |
| `custom` | +19.41% (PF 1.88) | +17.16% (PF 1.74) | +14.79% (PF 1.61) | +6.20% (PF 1.24) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` | `custom` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-03-17 to 2025-06-15 | -1.03% (DD 8.1%, 32t) | +2.76% (DD 7.5%, 27t) | -2.64% (DD 9.2%, 33t) | +6.55% (DD 5.8%, 15t) | +0.38% (DD 5.9%, 13t) | +9.41% (DD 4.1%, 6t) |
| Fold 2 | 2025-06-15 to 2025-09-13 | +15.82% (DD 7.6%, 31t) | +9.15% (DD 6.7%, 22t) | +12.91% (DD 5.7%, 33t) | +7.64% (DD 5.7%, 17t) | +4.74% (DD 4.2%, 9t) | +4.41% (DD 4.6%, 6t) |
| Fold 3 | 2025-09-13 to 2025-12-12 | -4.07% (DD 5.2%, 14t) | -7.04% (DD 7.8%, 16t) | -3.03% (DD 5.2%, 12t) | -5.73% (DD 6.1%, 10t) | -1.54% (DD 3.4%, 5t) | -0.70% (DD 2.7%, 4t) |
| Fold 4 | 2025-12-12 to 2026-03-12 | -2.33% (DD 7.4%, 12t) | -4.02% (DD 7.0%, 22t) | -3.53% (DD 6.6%, 11t) | -1.89% (DD 3.4%, 5t) | -3.40% (DD 5.1%, 6t) | -2.17% (DD 3.4%, 3t) |
| Fold 5 | 2026-03-12 to 2026-06-10 | -2.01% (DD 6.2%, 25t) | -3.95% (DD 7.9%, 34t) | -6.83% (DD 9.1%, 29t) | -6.36% (DD 9.5%, 21t) | -0.96% (DD 4.5%, 14t) | -2.84% (DD 5.9%, 10t) |
| Fold 6 | 2026-06-10 to 2026-09-08 | +8.34% (DD 6.4%, 25t) | +4.20% (DD 4.3%, 21t) | +7.09% (DD 7.1%, 22t) | +8.50% (DD 5.8%, 13t) | -3.33% (DD 6.2%, 12t) | +3.67% (DD 2.4%, 4t) |
| Fold 7 | 2026-09-08 to 2026-12-07 | -8.28% (DD 8.3%, 24t) | -1.24% (DD 6.9%, 24t) | -10.77% (DD 11.5%, 26t) | -6.71% (DD 7.8%, 12t) | -1.66% (DD 4.9%, 8t) | +0.61% (DD 3.8%, 4t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 98.8 | -2.25% | 21.47% | -0.05 | 192 | 34.4% | 0.97 | $-76.03 | +0.34% (4/7) |
| 2 | `ichimoku:classic_relaxed_kumo` | 94.2 | -2.42% | 29.94% | -0.04 | 226 | 31.9% | 0.97 | $-86.68 | -0.26% (3/7) |
| 3 | `ichimoku:crypto_strict_kijun` | 87.9 | -4.14% | 22.09% | -0.09 | 221 | 29.0% | 0.94 | $-91.08 | -0.02% (3/7) |
| 4 | `ichimoku:crypto_relaxed_kijun` | 35.3 | -19.82% | 29.69% | -0.32 | 339 | 21.5% | 0.76 | $-151.82 | -2.36% (2/7) |
| 5 | `ichimoku:classic_relaxed_kijun` | 11.7 | -31.16% | 46.15% | -0.34 | 443 | 22.1% | 0.70 | $-181.75 | -4.80% (2/7) |
| 6 | `ichimoku:classic_strict_kijun` | 0.1 | -32.35% | 41.22% | -0.39 | 379 | 21.9% | 0.65 | $-178.75 | -4.76% (1/7) |

## 5. Decision Summary

- **Highest-Scoring Configured Strategy:** `custom` (Score `100.0/100`, Return `+17.16%`, MaxDD `10.88%`, PF `1.74`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 4 pairs returned `-35.54%` with `71.88%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
