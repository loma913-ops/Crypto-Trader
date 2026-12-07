# Autonomous Spot Crypto Trading Agent

A hands-off, autonomous crypto-to-crypto spot trading agent designed for Firebase (Python 3.14 on Cloud Run functions) executing pluggable 4-hour trend-following strategies on Poloniex behind a portable `ExchangeAdapter`.

## Table of Contents

- [1. Key Features](#1-key-features)
- [2. Architecture Overview](#2-architecture-overview)
- [3. Repository Structure](#3-repository-structure)
- [4. Stage 1 Quickstart & Strategy Comparison](#4-stage-1-quickstart--strategy-comparison)
- [5. Roadmap](#5-roadmap)

## 1. Key Features

- **Pluggable Strategy Registry:** Five config-selected pure-Python `Decimal` strategies (`donchian_ema`, `keltner_breakout`, `supertrend_rsi`, `dual_ema_adx`, and strictly causal `ichimoku`) sharing unified ATR stops and cooldowns.
- **Strategy Comparison Framework:** Side-by-side historical, walk-forward, and config-weighted scorecard reports (`reports/strategy_comparison.md`) on identical candle windows.
- **Anti-Overfitting Optimizer:** Strict 70/30 Train/Holdout plateau explorer (`backtest/optimize_strategies.py` -> `reports/optimization_report.md`) that rejects isolated parameter spikes and outputs copy-pasteable TOML blocks for human review.
- **Portable Exchange Layer:** Isolated `ExchangeAdapter` interface with a Poloniex Spot V3 REST implementation and config-driven token-bucket + `Retry-After` rate limiting.
- **Fail-Fast Configuration:** Strict TOML config validation (`config/agent_config.toml`) with zero hardcoded parameter fallbacks.
- **Risk & Portfolio Rails:** Volatility-adjusted sizing, per-asset notional caps, minimum quote reserves, and drawdown circuit breakers.

## 2. Architecture Overview

```mermaid
flowchart LR
    CFG["config/agent_config.toml"] --> LOADER["functions/config.py"]
    LOADER --> REG["Strategy Registry (5 Strategies)"]
    RL["TokenBucketRateLimiter"] --> ADAPTER["ExchangeAdapter (PoloniexSpotAdapter)"]
    ADAPTER --> CORE["Deterministic Core (strategies/ + risk.py)"]
    REG --> CORE
    CORE --> BT["Stage 1 Backtest & Strategy Comparison"]
```

## 3. Repository Structure

```text
Crypto-Trader/
├── config/
│   └── agent_config.toml           # Fail-fast static configuration & active_strategy selector
├── functions/
│   ├── config.py                   # Strict TOML config loader & validator
│   ├── adapters/
│   │   ├── base.py                 # ExchangeAdapter protocol & Decimal models
│   │   └── poloniex.py             # Poloniex Spot V3 REST adapter with rate limiting
│   ├── ops/
│   │   └── rate_limit.py           # TokenBucketRateLimiter & Retry-After parser
│   └── core/
│       ├── risk.py                 # Position sizing, precision rounding & circuit breakers
│       ├── strategy.py             # Strategy facade re-exporting registry & contracts
│       └── strategies/
│           ├── base.py             # TradingStrategy protocol, signals, ranking & ATR ratchet
│           ├── indicators.py       # Pure-Python Decimal EMA, ATR, RSI, Supertrend, ADX, Midpoint
│           ├── donchian_ema.py     # Donchian channel breakout + EMA trend strategy
│           ├── keltner_breakout.py # Keltner Channel ATR breakout + macro EMA strategy
│           ├── supertrend_rsi.py   # Supertrend + RSI momentum + macro EMA strategy
│           ├── dual_ema_adx.py     # Dual EMA crossover + ADX trend-strength strategy
│           ├── ichimoku.py         # Strictly causal Ichimoku Kinko Hyo strategy
│           └── registry.py         # Strategy factory & registry
├── backtest/
│   ├── fetch_candles.py            # Paginated 4h OHLCV & /markets downloader
│   ├── run_backtest.py             # Active-strategy Stage 1 report (reports/stage1_summary.md)
│   ├── compare_strategies.py       # Side-by-side comparison (reports/strategy_comparison.md)
│   └── optimize_strategies.py      # Anti-overfitting Train/Holdout plateau explorer
├── reports/
│   ├── stage1_summary.md           # Active strategy validation & Canary feasibility summary
│   ├── strategy_comparison.md      # Head-to-head 5-strategy comparison report
│   └── optimization_report.md      # Read-only plateau optimization & Holdout verdicts
├── tests/                          # Pytest unit tests
└── pyproject.toml                  # Python 3.14 project metadata (uv)
```

## 4. Stage 1 Quickstart & Strategy Comparison

1. Install dependencies with `uv`:

```powershell
uv sync
```

2. Run the unit test suite:

```powershell
uv run pytest
```

3. Download 2+ years of Poloniex 4-hour candles and live `/markets` rules into `data/candles/` (gitignored):

```powershell
uv run python -m backtest.fetch_candles
```

4. Run the active strategy validation report (writes `reports/stage1_summary.md`):

```powershell
uv run python -m backtest.run_backtest
```

5. Compare all registered strategies side-by-side (writes `reports/strategy_comparison.md`):

```powershell
uv run python -m backtest.compare_strategies
```

6. Run the read-only anti-overfitting strategy optimizer (writes `reports/optimization_report.md` with Train/Holdout verdicts and copy-pasteable TOML blocks):

```powershell
uv run python -m backtest.optimize_strategies
```

To switch the active trading strategy, update `strategy.active_strategy` in `config/agent_config.toml` (`"donchian_ema"`, `"keltner_breakout"`, `"supertrend_rsi"`, `"dual_ema_adx"`, or `"ichimoku"`).

## 5. Roadmap

- **Stage 1 (Complete):** Pluggable 5-strategy `Decimal` engine, risk rails, config-driven rate limiting, fail-fast config, Poloniex public adapter, strategy comparison framework, unit tests, and historical validation.
- **Stage 2 (Next):** Firebase Cloud Functions (2nd gen, `europe-west4`), backend-only Firestore store and `firestore.rules`, Gemini Developer API veto gate, keyless RSS/status aggregator, `PaperAdapter`, and Telegram webhook.
- **Stage 3 (Final):** Micro-live Canary (`max_capital_override_usdt`) graduating to full Live mode.
