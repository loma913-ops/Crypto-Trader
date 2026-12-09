# Autonomous Spot Crypto Trading Agent

A hands-off, autonomous crypto-to-crypto spot trading agent designed for Firebase (Cloud Run functions 2nd gen `python313`, local dev Python 3.14) executing pluggable single-timeframe or multi-timeframe (4-hour regime + 1-hour entry) trend-following strategies (configurable via `config/agent_config.toml`) on Kraken Pro behind a portable `ExchangeAdapter`, protected by deterministic risk rails, an on-demand Gemini veto gate, and bidirectional Telegram controls.

## Table of Contents

- [1. Key Features](#1-key-features)
- [2. Architecture Overview](#2-architecture-overview)
- [3. Repository Structure](#3-repository-structure)
- [4. Stage 1 Quickstart & Strategy Comparison](#4-stage-1-quickstart--strategy-comparison)
- [5. Risk Configuration & Profiles](#5-risk-configuration--profiles)
- [6. Stage 2 Deployment & Secrets Runbook](#6-stage-2-deployment--secrets-runbook)
- [7. Roadmap](#7-roadmap)

## 1. Key Features

- **Pluggable Strategy Registry & MTF Mode:** Seven config-selected pure-Python `Decimal` strategies with optional Multi-Timeframe (`HOUR_4` regime + `HOUR_1` entry) execution.
- **Portable Exchange Layer:** `ExchangeAdapter` protocol backed by a Kraken Pro Spot REST adapter (`HMAC-SHA512`) and an isolated Firestore `PaperAdapter` for `SHADOW` mode.
- **Fail-Closed LLM Veto Gate:** On-demand `gemini-3.8-flash` qualitative filter evaluating `defusedxml`-sanitized RSS feeds and Kraken venue health flags.
- **Transactional Firestore State & Lockdown:** Native UTC `Timestamp` persistence, optimistic `revision` concurrency, append-only event ledgers, and deny-all client `firestore.rules`.
- **Authenticated Telegram Controls:** Secret-token and sender-allowlisted webhook with `/status`, `/pause`, `/resume`, `/sync`, `/flatten`, `/llm`, `/health`, and daily `00:00 UTC` heartbeats.
- **Fail-Fast Configuration:** Strict TOML config validation (`config/agent_config.toml`) with zero hardcoded parameter fallbacks.

## 2. Architecture Overview

```mermaid
flowchart TD
    CS["Cloud Scheduler (Configured UTC Cron)"] --> LOOP["functions/main.py: trading_cycle"]
    TG_USER["Operator (Telegram App)"] -->|"Webhook + Secret Token"| TG_FN["functions/main.py: telegram_webhook"]

    subgraph CORE["Cloud Run Functions 2nd Gen (python313, europe-west4)"]
        LOOP --> RECON["core/reconciler.py (Balances, Cashflows, Stops, Dust)"]
        RECON --> EXEC["core/executor.py (Strategy-Agnostic Orchestrator)"]
        EXEC --> STRAT["core/strategies/ (custom + Risk Engine)"]
        EXEC --> VETO["llm/veto_gate.py (gemini-3.8-flash Fail-Closed)"]
        VETO --> NEWS["llm/news_fetcher.py (defusedxml RSS + Venue Health)"]
        TG_FN --> TG["ops/telegram.py (Auth + 7 Commands + Alerts)"]
        TG --> RECON
        TG --> EXEC
    end

    subgraph ADAPTER["ExchangeAdapter Boundary"]
        KRAKEN["adapters/kraken.py (Public + HMAC-SHA512 Private)"]
        PAPER["adapters/paper.py (Firestore Paper Trading)"]
    end

    RECON --> ADAPTER
    EXEC --> ADAPTER
    EXEC --> STORE["ops/store.py (Transactions + Batched Reads)"]
    TG --> STORE
    STORE --> FS[("Cloud Firestore (Deny-All Client Rules)")]
    LOOP -.->|"Read Secrets"| SM["Secret Manager (OPS_SECRETS + EXCHANGE_SECRETS)"]
    TG_FN -.->|"Read Secrets"| SM
```

## 3. Repository Structure

```text
Crypto-Trader/
├── config/
│   ├── agent_config.toml               # Fail-fast static configuration (strategy, risk, Firebase, LLM, news, Telegram)
│   └── gcf_artifacts_cleanup_policy.json # Artifact Registry retention policy (keep 3, delete >1d)
├── functions/
│   ├── main.py                         # Cloud Run functions 2nd gen entrypoints (trading_cycle + telegram_webhook)
│   ├── config.py                       # Strict TOML config loader & validator (zero hardcoded fallbacks)
│   ├── requirements.txt                # Production-only exported dependencies for Firebase deploy
│   ├── adapters/
│   │   ├── base.py                     # ExchangeAdapter protocol, exceptions & Decimal models
│   │   ├── kraken.py                   # Kraken Pro Spot REST adapter (public + HMAC-SHA512 private)
│   │   └── paper.py                    # Conservative Firestore-backed Shadow PaperAdapter
│   ├── core/
│   │   ├── reconciler.py               # Balance sync, dust boundary, cashflow HWM adjustment, stop sync
│   │   ├── executor.py                 # Trading cycle orchestrator, IOC/Market/Stop execution, flatten
│   │   ├── risk.py                     # Position sizing, precision rounding & circuit breakers
│   │   ├── strategy.py                 # Strategy facade re-exporting registry & contracts
│   │   └── strategies/                 # Pluggable pure-Python Decimal strategies, MTF coordinator & indicators
│   ├── llm/
│   │   ├── news_fetcher.py             # Keyless RSS/Atom aggregator via defusedxml & rate limiting
│   │   └── veto_gate.py                # Fail-closed Gemini Developer API veto gate (google-genai)
│   └── ops/
│       ├── clock.py                    # Shared UTC clock and midnight boundary helpers
│       ├── rate_limit.py               # TokenBucketRateLimiter, backoff helper & Retry-After parser
│       ├── secrets.py                  # Fail-fast OPS_SECRETS & EXCHANGE_SECRETS JSON loader
│       ├── store.py                    # Transactional Firestore store (native UTC Timestamps, revisions)
│       └── telegram.py                 # Rate-limited Telegram client & authenticated webhook router
├── backtest/
│   ├── fetch_candles.py                # Kraken AssetPairs & single-pass /0/public/Trades OHLCV aggregator (supports --matrix, --ohlc-only)
│   ├── fetch_research_history.py       # Optional research-only 2019+ multi-cycle historical OHLCV importer
│   ├── run_backtest.py                 # Active-strategy Stage 1 report (Sharpe, bootstrap, blind WF, regimes)
│   ├── compare_strategies.py           # Side-by-side 7-strategy comparison & optional cross-timeframe matrix
│   ├── walk_forward.py                 # Shared L1-plateau grid builder & rolling/anchored walk-forward engine
│   └── optimize_strategies.py          # Anti-overfitting 70/30 Train/Holdout plateau & walk-forward explorer
├── scripts/
│   ├── prepare_deploy.py               # Validates config, bundles agent_config.toml, exports requirements.txt
│   ├── bootstrap_firestore.py          # Explicit idempotent SHADOW mode Firestore seeder
│   └── verify_kraken_readonly.py       # Read-only Kraken Pro private balance, stop-loss & ledger verifier
├── reports/
│   ├── strategy_backtest_summary.md    # Active strategy validation & Canary feasibility summary
│   ├── strategy_backtest_trades.md     # Full chronological buy/sell trade log for visual inspection
│   ├── strategy_comparison.md          # Head-to-head 7-strategy comparison report
│   └── optimization_report.md          # Read-only plateau optimization & Holdout verdicts
├── tests/                              # Stage 1 + Stage 2 Pytest unit and integration test suite
├── firestore.rules                     # Strict backend-only deny-all client SDK security rules
├── firebase.json                       # Firebase Firestore rules & python313 2nd gen functions config
├── .firebaserc                         # Default Firebase project alias (crypto-trader-bot-drh)
└── pyproject.toml                      # Python 3.14 project metadata & editable functions/ layout (uv)
```

## 4. Stage 1 Quickstart & Strategy Comparison

1. Install dependencies with `uv`:

```powershell
uv sync
```

2. Run the full unit and integration test suite:

```powershell
uv run pytest
```

3. Download live Kraken Pro `/0/public/AssetPairs` rules and aggregate multi-year OHLCV candles from `/0/public/Trades` (configured by `exchange.candle_interval`, default `HOUR_1`, plus `strategy.mtf.regime_interval` `HOUR_4` when `[strategy.mtf].enabled = true`; pass `--matrix` to include `comparison.timeframe_matrix` intervals, or `--ohlc-only` for a fast 720-bar `/0/public/OHLC` snapshot) into `data/candles/` (gitignored, with automatic resumable checkpoints):

```powershell
uv run python -m backtest.fetch_candles
```

4. Run the active strategy validation report (writes `reports/strategy_backtest_summary.md` and `reports/strategy_backtest_trades.md`, including annualized Sharpe, trade bootstrap p-value, strategy-agnostic blind walk-forward folds, and market-regime breakdown):

```powershell
uv run python -m backtest.run_backtest
```

5. Compare all registered strategies side-by-side (writes `reports/strategy_comparison.md`; add `--matrix` to evaluate `DAY_1`, `HOUR_4`, and `MTF_4H_1H` robustness):

```powershell
uv run python -m backtest.compare_strategies
```

6. Run the read-only anti-overfitting strategy optimizer (writes `reports/optimization_report.md`, enforcing Holdout sample-size/Sharpe/bootstrap significance gates and rolling/anchored walk-forward summaries):

```powershell
uv run python -m backtest.optimize_strategies
```

7. *(Optional Research-Only Multi-Cycle Validation)* Download `2019+` historical candles into `data/candles_research/` (isolated from Kraken `data/candles/`) and run overrides with `--candles-dir` and `--watchlist`:

```powershell
uv run python -m backtest.fetch_research_history
uv run python -m backtest.compare_strategies --candles-dir data/candles_research --watchlist BTC_USDC,ETH_USDC,LINK_USDC --matrix
```

To switch the active trading strategy, update `strategy.active_strategy` in `config/agent_config.toml` (`"custom"`, `"supertrend_rsi"`, `"donchian_ema"`, `"keltner_breakout"`, `"dual_ema_adx"`, `"ichimoku"`, or `"parabolic_sar"`).

To switch the trading timeframe across backtesting, comparison, optimization, and live/shadow execution, update `exchange.candle_interval` (default `"HOUR_1"`), `[strategy.mtf]` (`enabled = true`, `regime_interval = "HOUR_4"`, `allow_regime_bar_entry = true`), and `firebase.schedule_cron` (default `"1 * * * *"`) in `config/agent_config.toml`. `candle_interval_seconds`, candle cache filenames, CAGR scaling, cooldown durations, and day-based walk-forward bar counts (`backtest.walk_forward_*_days`) adjust automatically.

An optional cross-asset leader regime gate (`[strategy.common]` `leader_regime_enabled = true`, `leader_regime_symbol = "BTC_USDC"`) requires the leader symbol's higher-timeframe regime to be bullish before opening altcoin positions while never blocking entries on the leader symbol itself.

## 5. Risk Configuration & Profiles

Position sizing and portfolio circuit breakers are configured under `[risk]` in `config/agent_config.toml` and enforced by `functions/core/risk.py`.

### Parameter Reference

- **`risk_per_trade_pct`:** Maximum share of effective equity risked per trade if the initial `3.0 * ATR(14)` stop-loss is hit (wider stops automatically produce smaller position sizes).
- **`max_asset_notional_pct`:** Hard cap on the notional size of any single position as a fraction of effective equity.
- **`min_quote_reserve_pct`:** Minimum share of effective equity kept uninvested in `USDC` (new entries only spend free `USDC` above this reserve, after setting aside estimated entry fees).
- **`min_notional_buffer_multiplier`:** Safety multiplier above Kraken Pro's `costmin` (`1.05` requires at least `1.05` quote on a `1.00` minimum) to avoid orders that become untradable dust after fees or rounding.
- **`max_open_positions`:** Maximum number of concurrent open positions allowed across the portfolio.
- **`max_total_open_risk_pct`:** Maximum aggregate mark-to-market stop-loss risk across all open positions as a fraction of effective equity (new entries are scaled down or blocked once the portfolio open-risk budget is reached).
- **`daily_loss_halt_pct`:** Equity drop from the daily baseline that triggers a `FINANCIAL` halt (`HALTED_SOFT`), requiring `/resume confirm <nonce>` in Telegram.
- **`max_drawdown_halt_pct`:** Equity drop from the portfolio High-Water Mark (`hwm_usdc`, adjusted for manual cashflows) that triggers a `FINANCIAL` halt (`HALTED_SOFT`).
- **`max_consecutive_errors`:** Number of consecutive cycle/API/reconciliation errors that triggers an `OPERATIONAL` halt (`HALTED_SOFT`).

### Risk Profiles

Copy one of the profiles below into `[risk]` in `config/agent_config.toml` to adjust risk appetite (then re-run `uv run pytest` and `uv run python -m backtest.run_backtest` to verify behavior before deploying):

| Setting | Conservative (Default) | Moderate-Aggressive | High-Risk (Concentrated) |
| :--- | :--- | :--- | :--- |
| `risk_per_trade_pct` | `"0.010"` (1.0%) | `"0.020"` (2.0%) | `"0.035"` (3.5%) |
| `max_asset_notional_pct` | `"0.25"` (25%) | `"0.35"` (35%) | `"0.50"` (50%) |
| `min_quote_reserve_pct` | `"0.15"` (15%) | `"0.10"` (10%) | `"0.05"` (5%) |
| `min_notional_buffer_multiplier` | `"1.05"` | `"1.05"` (keep) | `"1.05"` (keep) |
| `max_open_positions` | `3` | `3` | `4` |
| `max_total_open_risk_pct` | `"0.025"` (2.5%) | `"0.045"` (4.5%) | `"0.080"` (8.0%) |
| `daily_loss_halt_pct` | `"0.05"` (5%) | `"0.08"` (8%) | `"0.12"` (12%) |
| `max_drawdown_halt_pct` | `"0.20"` (20%) | `"0.25"` (25%) | `"0.35"` (35%) |
| `max_consecutive_errors` | `3` | `3` (keep) | `3` (keep) |

> **Note:** When increasing `risk_per_trade_pct` and `max_asset_notional_pct`, widen `daily_loss_halt_pct` and `max_drawdown_halt_pct` proportionally so normal volatility does not repeatedly trip `HALTED_SOFT`. Keep `min_notional_buffer_multiplier` and `max_consecutive_errors` unchanged, as they are execution and API safety guards rather than risk-appetite controls.

## 6. Stage 2 Deployment & Secrets Runbook

Stage 2 deploys to Firebase Blaze (`crypto-trader-bot-drh`) in `europe-west4` with `config/runtime.mode = "SHADOW"`, where `PaperAdapter` runs 100% isolated on virtual equity (`USDC` quote currency, Kraken Pro Tier 1 `0.80%` taker fee estimate) and private Kraken writes remain disabled.

### 6.1 Project Infrastructure (Provisioned)

1. **Firebase & GCP Project:** `crypto-trader-bot-drh` linked to Cloud Billing (Blaze) in `.firebaserc`.
2. **Firestore Database:** `(default)` Native Mode (`standard`) in **`europe-west4`**.
3. **Billing Guardrails:** Monthly budget alert (`5 EUR`) with thresholds at `40%` (`2 EUR`), `100%` (`5 EUR`), and `100%` forecasted spend.
4. **Artifact Registry Cleanup:** `gcf-artifacts` in `europe-west4` configured via `config/gcf_artifacts_cleanup_policy.json` (retains the 3 most recent images and deletes older images after 1 day).

### 6.2 Secret Manager Setup (`OPS_SECRETS` & `EXCHANGE_SECRETS`)

Both secret containers exist in Secret Manager (`EXCHANGE_SECRETS` Version 1 is `{}` for `SHADOW` mode). Before deploying, populate `OPS_SECRETS` Version 1 in Google Cloud Console (or via `gcloud secrets versions add`) with:

```json
{
  "telegram_bot_token": "123456789:AA...",
  "telegram_webhook_secret": "replace-with-strong-random-hex-secret",
  "telegram_allowed_chat_ids": [123456789],
  "telegram_allowed_user_ids": [123456789],
  "gemini_api_key": "AIza..."
}
```

Generate a random `telegram_webhook_secret` locally without writing it to disk:

```powershell
uv run python -c "import secrets; print(secrets.token_hex(32))"
```

When promoting to Stage 3 `CANARY`, create a **withdrawal-disabled** Kraken Pro API key with permissions strictly limited to `Query Funds`, `Query Open Orders & Trades`, `Query Closed Orders & Trades`, `Query Ledger Entries`, `Create & Modify Orders`, and `Cancel & Close Orders`, then add a new version to `EXCHANGE_SECRETS` (`kraken_api_key`, `kraken_api_secret`).

### 6.3 Bootstrap, Deploy & Register Webhook

1. **Bootstrap Firestore** (one-time idempotent seed for `config/runtime`, `state/portfolio`, `paper_state/account`, and `FLAT` `positions/{symbol}`):

```powershell
uv run python scripts/bootstrap_firestore.py --project crypto-trader-bot-drh
```

2. **Option 1: Deploy Firestore rules and Cloud Run functions (2nd gen, `python313`):**

```powershell
firebase deploy --only firestore:rules,functions --project crypto-trader-bot-drh
```

3. **Option 2: Deploy Cloud Run functions (2nd gen, `python313`):**

```powershell
firebase deploy --only functions --project crypto-trader-bot-drh
```

(`firebase.json` runs `uv run python scripts/prepare_deploy.py` automatically during `predeploy` to validate `config/agent_config.toml`, bundle `functions/agent_config.toml`, and export `functions/requirements.txt`.)

4. **Register the Telegram Bot webhook** using the deployed `telegram_webhook` HTTPS URL printed by `firebase deploy` and the `telegram_webhook_secret` stored in `OPS_SECRETS`:

```powershell
curl -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" `
  -H "Content-Type: application/json" `
  -d '{"url":"https://europe-west4-crypto-trader-bot-drh.cloudfunctions.net/telegram_webhook","secret_token":"<TELEGRAM_WEBHOOK_SECRET>"}'
```

5. **Verify live operation:** Send `/status`, `/health`, `/sync`, and `/llm` in Telegram and confirm Cloud Scheduler triggers `trading_cycle` on `firebase.schedule_cron` (default `1 * * * *` UTC for `HOUR_1` entry evaluation).

### 6.4 Pre-Stage 3 Read-Only Kraken Pro Verification

Before switching `config/runtime.mode` from `"SHADOW"` to `"CANARY"`, verify your withdrawal-disabled Kraken Pro API key (private order writes are hard-blocked; requires only `Query Funds`, `Query Open Orders & Trades`, `Query Closed Orders & Trades`, and `Query Ledger Entries`):

```powershell
$env:EXCHANGE_SECRETS = '{"kraken_api_key":"...","kraken_api_secret":"..."}'
uv run python scripts/verify_kraken_readonly.py --days 14
```

## 7. Roadmap

- **Stage 1 (Complete):** Pluggable 7-strategy `Decimal` engine, risk rails, config-driven rate limiting, fail-fast config, Kraken Pro public adapter, strategy comparison framework, anti-overfitting Sharpe/bootstrap/walk-forward validation, unit tests, and historical validation.
- **Stage 2 (Implemented; Pending Live Soak):** Firebase Cloud Functions (2nd gen, `europe-west4`), backend-only Firestore store and `firestore.rules`, `gemini-3.8-flash` veto gate, `defusedxml` RSS/venue health aggregator, conservative `PaperAdapter`, authenticated Telegram webhook, and deploy/bootstrap CLI scripts.
- **Stage 3 (Final):** Micro-live Canary (`max_capital_override_usdc` >= `$50` USDC) graduating to full Live mode.
