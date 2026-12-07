# Trading Strategy Comparison Report

- **Generated:** 2026-12-07 22:18 UTC
- **Execution Model:** Strict next-bar-open (`candles[t+1].open +/- slippage`), same-bar entry stop checks, net-liquidation end valuation
- **Aligned Evaluation Window:** 2024-10-12 08:00 UTC to 2026-12-07 16:00 UTC (4719 bars, common warmup=200, candle gaps=0)
- **Watchlist:** BTC_USDT, ETH_USDT, SOL_USDT, LINK_USDT
- **Equal-Weight Buy & Hold Benchmark:** Return `-38.89%`, MaxDD `71.55%`
- **Seed Capital:** `$400.00` USDT
- **Cost Assumptions:** Taker fee `0.20%` + Slippage `0.20%` per leg
- **Shared Risk & Stop Rails:** Risk/Trade `1.00%`, Max Asset `25%`, Min Reserve `15%`, ATR `14` x `3.0`, Cooldown `3` bars
- **Scorecard Weights:** Return `0.25`, Calmar `0.25`, PF `0.20`, Rolling Avg Return `0.20`, Rolling Positive Ratio `0.10`

> **Bias Disclosure:** `donchian_ema` parameters were previously selected via a full-sample sensitivity grid, whereas `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, and `ichimoku` are evaluated on literature defaults. Always verify blind walk-forward performance in `reports/stage1_summary.md` and slippage sensitivity below.

## 1. Head-to-Head Configured Strategies (Next-Bar-Open)

| Rank | Strategy | Score | Total Return | CAGR | MaxDD | Calmar | Trades | Win Rate | PF | Closed PnL | Excl Top-3 PnL | Breaches (D/DD) | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `donchian_ema` | **100.0** | +13.70% | +6.15% | 20.63% | 0.30 | 176 | 34.7% | 1.17 | $+54.82 | $-33.20 | 1/2 | +2.09% (3/6) |
| 2 | `keltner_breakout` | **84.3** | +8.45% | +3.84% | 24.41% | 0.16 | 152 | 32.9% | 1.12 | $+33.80 | $-38.13 | 1/1 | +1.65% (3/6) |
| 3 | `supertrend_rsi` | **78.9** | +5.43% | +2.49% | 17.86% | 0.14 | 109 | 34.9% | 1.10 | $+21.72 | $-47.99 | 0/1 | +1.42% (3/6) |
| 4 | `dual_ema_adx` | **46.8** | -0.10% | -0.05% | 20.68% | -0.00 | 116 | 33.6% | 1.00 | $-0.40 | $-68.93 | 0/1 | +0.34% (1/6) |
| 5 | `ichimoku` | **5.0** | -16.99% | -8.28% | 34.42% | -0.24 | 292 | 25.7% | 0.82 | $-67.96 | $-143.26 | 0/1 | -2.21% (2/6) |
| B&H | `equal_weight_buy_hold` | N/A | -38.89% | N/A | 71.55% | N/A | 4 | N/A | N/A | N/A | N/A | N/A | N/A |

## 2. Slippage Sensitivity Stress Test (Fixed 0.20% Taker Fee)

| Strategy | Slip 0.1%/leg | Slip 0.2%/leg | Slip 0.3%/leg | Slip 0.5%/leg |
| --- | --- | --- | --- | --- |
| `donchian_ema` | +21.30% (PF 1.27) | +13.70% (PF 1.17) | +6.77% (PF 1.08) | -5.46% (PF 0.93) |
| `ichimoku` | -7.82% (PF 0.92) | -16.99% (PF 0.82) | -25.08% (PF 0.74) | -38.50% (PF 0.61) |
| `keltner_breakout` | +14.94% (PF 1.21) | +8.45% (PF 1.12) | +2.50% (PF 1.03) | -8.12% (PF 0.89) |
| `supertrend_rsi` | +9.92% (PF 1.19) | +5.43% (PF 1.10) | +1.27% (PF 1.02) | -6.35% (PF 0.89) |
| `dual_ema_adx` | +4.46% (PF 1.08) | -0.10% (PF 1.00) | -4.31% (PF 0.92) | -11.91% (PF 0.80) |

## 3. Rolling 90-Day Window Comparison

| Window | Period (UTC) | `donchian_ema` | `ichimoku` | `keltner_breakout` | `supertrend_rsi` | `dual_ema_adx` |
| --- | --- | --- | --- | --- | --- | --- |
| Fold 1 | 2025-04-10 to 2025-07-09 | +0.29% (DD 15.4%, 29t) | +1.61% (DD 12.1%, 34t) | +2.37% (DD 12.1%, 23t) | -0.98% (DD 8.7%, 13t) | -1.37% (DD 11.1%, 16t) |
| Fold 2 | 2025-07-09 to 2025-10-07 | +20.52% (DD 7.7%, 25t) | +11.80% (DD 10.6%, 44t) | +19.03% (DD 6.6%, 22t) | +5.43% (DD 7.0%, 16t) | +13.66% (DD 6.9%, 18t) |
| Fold 3 | 2025-10-07 to 2026-01-05 | -3.00% (DD 5.1%, 6t) | -10.10% (DD 12.0%, 22t) | -3.44% (DD 5.8%, 6t) | +0.52% (DD 0.2%, 0t) | -1.82% (DD 3.4%, 3t) |
| Fold 4 | 2026-01-05 to 2026-04-05 | -6.15% (DD 8.0%, 17t) | -10.36% (DD 12.0%, 40t) | -7.33% (DD 8.0%, 13t) | -5.42% (DD 7.4%, 8t) | -2.43% (DD 4.4%, 6t) |
| Fold 5 | 2026-04-05 to 2026-07-04 | -4.03% (DD 7.1%, 16t) | -5.50% (DD 9.5%, 30t) | -5.58% (DD 8.2%, 16t) | -1.51% (DD 3.2%, 9t) | -1.75% (DD 4.6%, 12t) |
| Fold 6 | 2026-07-04 to 2026-10-02 | +4.88% (DD 9.7%, 30t) | -0.68% (DD 10.9%, 57t) | +4.87% (DD 7.5%, 24t) | +10.50% (DD 8.9%, 21t) | -4.27% (DD 10.6%, 23t) |

## 4. Ichimoku Preset Sensitivity (Crypto 24/7 vs. Classic, Strict vs. Relaxed)

| Rank | Preset | Score | Total Return | MaxDD | Calmar | Trades | Win Rate | PF | Excl Top-3 PnL | Rolling Avg |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `ichimoku:crypto_relaxed_kumo` | 100.0 | -10.93% | 34.83% | -0.15 | 252 | 31.3% | 0.90 | $-119.96 | -0.71% (3/6) |
| 2 | `ichimoku:crypto_strict_kijun` | 67.8 | -16.99% | 34.42% | -0.24 | 292 | 25.7% | 0.82 | $-143.26 | -2.21% (2/6) |
| 3 | `ichimoku:classic_relaxed_kumo` | 52.3 | -25.29% | 42.88% | -0.30 | 301 | 26.9% | 0.80 | $-166.53 | -2.44% (2/6) |
| 4 | `ichimoku:classic_strict_kijun` | 30.4 | -31.58% | 44.85% | -0.36 | 432 | 23.1% | 0.74 | $-180.99 | -3.73% (2/6) |
| 5 | `ichimoku:crypto_relaxed_kijun` | 14.9 | -32.67% | 42.15% | -0.40 | 413 | 21.3% | 0.72 | $-202.37 | -4.68% (1/6) |
| 6 | `ichimoku:classic_relaxed_kijun` | 5.0 | -41.27% | 52.89% | -0.41 | 511 | 22.7% | 0.69 | $-218.32 | -5.58% (2/6) |

## 5. Decision Summary

- **Highest-Scoring Configured Strategy:** `donchian_ema` (Score `100.0/100`, Return `+13.70%`, MaxDD `20.63%`, PF `1.17`).
- **Benchmark Context:** Equal-weight Buy & Hold across the 4 pairs returned `-38.89%` with `71.55%` MaxDD over the exact same window.
- **How to Switch Active Strategy:** Set `strategy.active_strategy` in `config/agent_config.toml` and re-run `uv run pytest` and `uv run python -m backtest.run_backtest`.
