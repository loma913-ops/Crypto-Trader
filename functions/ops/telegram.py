"""Authenticated Telegram Bot outbound client and HTTPS webhook command router."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal
import hmac
import json
import secrets
import time
from typing import Callable
import uuid

import httpx

from adapters.base import Candle, CurrencyHealth, ExchangeAPIError, ExchangeAdapter, MarketRules, split_symbol
from config import AgentConfig, ConfigError, TelegramConfig
from core.executor import execute_flatten
from core.reconciler import reconcile_state
from llm.news_fetcher import NewsFetcher
from llm.veto_gate import LlmVetoGate
from ops.clock import midnight_utc, utc_now
from ops.rate_limit import TokenBucketRateLimiter, compute_backoff_delay, parse_retry_after
from ops.secrets import OpsSecrets, SecretsError
from ops.store import CycleRecordDoc, FirestoreStore, LatestCycleInfo, PortfolioStateDoc, StoreError


_MAX_HTTP_ERROR_CHARS = 200
_MAX_ERROR_SNIPPET_CHARS = 160
_LATEST_CLOSED_CANDLE_BUFFER = 2


class TelegramAPIError(RuntimeError):
    """Raised when Telegram Bot API delivery fails after configured retries."""


class TelegramClient:
    """Rate-limited Telegram Bot API outbound sender."""

    def __init__(
        self,
        config: TelegramConfig,
        *,
        bot_token: str,
        http_client: httpx.Client | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        self._bot_token = bot_token
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            base_url=config.api_base_url,
            timeout=float(config.request_timeout_seconds),
        )
        self._rate_limiter = rate_limiter or TokenBucketRateLimiter(
            requests_per_second=config.rate_limit_requests_per_second,
            burst=config.rate_limit_burst,
            sleeper=sleeper,
        )
        self._sleeper = sleeper

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> TelegramClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def _truncate(self, text: str) -> str:
        if len(text) <= self._config.max_message_chars:
            return text
        return text[: max(1, self._config.max_message_chars - 16)].rstrip() + "\n...(truncated)"

    def send_message(self, chat_id: int, text: str) -> None:
        """Send a plain-text message to a Telegram chat respecting rate limits and Retry-After."""
        path = f"/bot{self._bot_token}/sendMessage"
        payload = {"chat_id": chat_id, "text": self._truncate(text)}
        attempts = self._config.max_retries + 1
        last_err = ""

        for attempt in range(attempts):
            self._rate_limiter.acquire()
            try:
                resp = self._client.post(path, json=payload)
            except httpx.TransportError as exc:
                last_err = str(exc)
                if attempt + 1 < attempts:
                    delay = compute_backoff_delay(
                        attempt,
                        self._config.retry_backoff_seconds,
                        self._config.max_retry_delay_seconds,
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if resp.status_code == 429:
                last_err = f"Telegram HTTP 429: {resp.text[:_MAX_HTTP_ERROR_CHARS]}"
                retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                delay = compute_backoff_delay(
                    attempt,
                    self._config.retry_backoff_seconds,
                    self._config.max_retry_delay_seconds,
                    retry_after_seconds=retry_after,
                )
                self._rate_limiter.penalize(delay)
                if attempt + 1 < attempts:
                    continue
                break

            if resp.status_code >= 500:
                last_err = f"Telegram HTTP {resp.status_code}: {resp.text[:_MAX_HTTP_ERROR_CHARS]}"
                if attempt + 1 < attempts:
                    delay = compute_backoff_delay(
                        attempt,
                        self._config.retry_backoff_seconds,
                        self._config.max_retry_delay_seconds,
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if resp.status_code >= 400:
                raise TelegramAPIError(
                    f"Telegram HTTP {resp.status_code}: {resp.text[:_MAX_HTTP_ERROR_CHARS]}"
                )
            return

        raise TelegramAPIError(f"Telegram sendMessage failed after {attempts} attempts: {last_err}")

    def broadcast(self, chat_ids: frozenset[int], text: str) -> None:
        """Send an alert or heartbeat to all authorized operator chat IDs."""
        for chat_id in sorted(chat_ids):
            self.send_message(chat_id, text)


def _format_age(age_seconds: float) -> str:
    """Format a non-negative duration in seconds into a compact human-readable string."""
    secs = max(0, int(age_seconds))
    if secs < 60:
        return f"{secs}s ago"
    if secs < 3600:
        return f"{secs // 60}m ago"
    return f"{secs / 3600:.1f}h ago"


class TelegramWebhookHandler:
    """Authenticated webhook command router for /status, /pause, /resume, /sync, /flatten, /llm, /health."""

    def __init__(
        self,
        *,
        config: AgentConfig,
        ops_secrets: OpsSecrets,
        store: FirestoreStore,
        adapter_factory: Callable[[str], ExchangeAdapter],
        telegram_client: TelegramClient,
        news_fetcher_factory: Callable[[], NewsFetcher] | None = None,
        veto_gate_factory: Callable[[], LlmVetoGate] | None = None,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self._config = config
        self._secrets = ops_secrets
        self._store = store
        self._adapter_factory = adapter_factory
        self._tg = telegram_client
        self._news_fetcher_factory = news_fetcher_factory
        self._veto_gate_factory = veto_gate_factory
        self._now_fn = now_fn

    @staticmethod
    def _get_header(headers: Mapping[str, str], target: str) -> str:
        lower_target = target.lower()
        for key, val in headers.items():
            if key.lower() == lower_target:
                return val
        return ""

    def _fetch_sync_inputs(
        self, adapter: ExchangeAdapter
    ) -> tuple[dict[str, MarketRules], dict[str, list[Candle]]]:
        watchlist = self._config.exchange.watchlist
        market_rules = adapter.get_market_rules(watchlist)
        now_ms = int(self._now_fn().timestamp() * 1000)
        candles_by_sym: dict[str, list[Candle]] = {}
        for sym in watchlist:
            raw = adapter.get_candles(
                sym,
                self._config.exchange.candle_interval,
                _LATEST_CLOSED_CANDLE_BUFFER,
                end_time_ms=now_ms,
            )
            candles_by_sym[sym] = [c for c in raw if c.close_time_ms <= now_ms]
        return market_rules, candles_by_sym

    def _exchange_label(self) -> str:
        return self._config.exchange.name.capitalize()

    def _issue_confirmation_nonce(
        self,
        portfolio: PortfolioStateDoc,
        action: str,
        now: datetime,
    ) -> tuple[str, int]:
        nonce = secrets.token_hex(self._config.execution.confirm_nonce_bytes)
        ttl = self._config.execution.confirm_nonce_ttl_seconds
        self._store.update_portfolio_state(
            portfolio.revision,
            pending_confirm_action=action,
            pending_confirm_nonce=nonce,
            pending_confirm_started_at=now,
            pending_confirm_duration_seconds=ttl,
            pending_confirm_expires_at=now + timedelta(seconds=ttl),
        )
        return nonce, ttl

    def _verify_confirmation_nonce(
        self,
        portfolio: PortfolioStateDoc,
        expected_action: str,
        provided_nonce: str,
        now: datetime,
        *,
        label: str,
    ) -> str | None:
        if (
            portfolio.pending_confirm_action != expected_action
            or not portfolio.pending_confirm_nonce
            or not hmac.compare_digest(
                provided_nonce.encode("utf-8"),
                portfolio.pending_confirm_nonce.encode("utf-8"),
            )
        ):
            return f"Invalid or missing {label} confirmation nonce."
        if portfolio.pending_confirm_expires_at is None or now > portfolio.pending_confirm_expires_at:
            self._store.update_portfolio_state(portfolio.revision, clear_pending_confirm=True)
            cmd = "/resume" if expected_action == "RESUME_REANCHOR" else "/flatten"
            return f"Confirmation nonce expired. Run {cmd} again to generate a new nonce."
        return None

    def handle_request(
        self,
        *,
        method: str,
        headers: Mapping[str, str],
        raw_body: bytes,
    ) -> tuple[int, str]:
        """Validate secret token, sender allowlist, and route Telegram commands."""
        if method.upper() != "POST":
            return 405, "Method Not Allowed"

        if len(raw_body) > self._config.telegram.max_webhook_payload_bytes:
            return 413, "Payload Too Large"

        provided_secret = self._get_header(headers, "X-Telegram-Bot-Api-Secret-Token")
        if not provided_secret or not hmac.compare_digest(
            provided_secret.encode("utf-8"),
            self._secrets.telegram_webhook_secret.encode("utf-8"),
        ):
            return 403, "Forbidden"

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return 400, "Bad Request"

        if not isinstance(payload, dict):
            return 400, "Bad Request"

        message = payload.get("message") or payload.get("edited_message")
        if not isinstance(message, dict):
            return 200, "OK"

        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        chat_id = chat.get("id")
        user_id = sender.get("id")

        if (
            isinstance(chat_id, bool)
            or not isinstance(chat_id, int)
            or isinstance(user_id, bool)
            or not isinstance(user_id, int)
        ):
            return 403, "Forbidden"

        if (
            chat_id not in self._secrets.telegram_allowed_chat_ids
            or user_id not in self._secrets.telegram_allowed_user_ids
        ):
            return 403, "Forbidden"

        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return 200, "OK"

        try:
            reply = self._dispatch_command(text.strip())
        except (StoreError, ExchangeAPIError, SecretsError, ConfigError) as exc:
            reply = f"Command failed: {exc}"
        self._tg.send_message(chat_id, reply)
        return 200, "OK"

    def _dispatch_command(self, text: str) -> str:
        parts = text.split()
        raw_cmd = parts[0].lower()
        cmd = raw_cmd.split("@", 1)[0]
        args = parts[1:]

        if cmd == "/status":
            return self._cmd_status()
        if cmd == "/pause":
            return self._cmd_pause()
        if cmd == "/resume":
            return self._cmd_resume(args)
        if cmd == "/sync":
            return self._cmd_sync()
        if cmd == "/flatten":
            return self._cmd_flatten(args)
        if cmd == "/llm":
            return self._cmd_llm()
        if cmd == "/health":
            return self._cmd_health()
        return (
            "Unknown command. Available commands: "
            "/status, /pause, /resume, /sync, /flatten, /llm, /health"
        )

    def _cmd_status(self) -> str:
        snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
        runtime = snap.runtime
        portfolio = snap.portfolio
        dd_pct = (
            ((portfolio.hwm_usdc - portfolio.equity_usdc) / portfolio.hwm_usdc) * Decimal("100")
            if portfolio.hwm_usdc > Decimal("0") and portfolio.equity_usdc < portfolio.hwm_usdc
            else Decimal("0")
        )
        lines = [
            f"Mode: {runtime.mode} | Strategy: {self._config.strategy.active_strategy}",
            f"Paused: {runtime.paused} | Halted: {runtime.halted} ({runtime.halt_type})",
        ]
        if runtime.halt_reason:
            lines.append(f"Halt Reason: {runtime.halt_reason}")
        if runtime.max_capital_override_usdc is not None:
            lines.append(
                f"Canary Cap: {runtime.max_capital_override_usdc:.2f} {self._config.exchange.quote_currency}"
            )
        lines.extend(
            [
                f"Equity: {portfolio.equity_usdc:.2f} | Free: {portfolio.free_usdc:.2f} {self._config.exchange.quote_currency}",
                f"HWM: {portfolio.hwm_usdc:.2f} | Drawdown: {dd_pct:.2f}% | Daily Base: {portfolio.daily_baseline_usdc:.2f}",
                "Positions:",
            ]
        )
        for sym in self._config.exchange.watchlist:
            pos = snap.positions[sym]
            if pos.status == "OPEN":
                lines.append(
                    f"- {sym}: OPEN qty={pos.qty} entry={pos.entry_price:.4f} stop={pos.stop_price:.4f}"
                )
            elif pos.cooldown_until_candle_at is not None:
                lines.append(
                    f"- {sym}: FLAT (cooldown until {pos.cooldown_until_candle_at.strftime('%Y-%m-%d %H:%M UTC')})"
                )
            else:
                lines.append(f"- {sym}: FLAT")
        return "\n".join(lines)

    def _cmd_pause(self) -> str:
        runtime = self._store.load_runtime_config()
        if runtime.paused:
            return "Agent is already paused."
        self._store.update_runtime_config(runtime.revision, paused=True)
        return "Agent paused. New entries blocked; open positions and Smart Orders remain active."

    def _cmd_sync(self) -> str:
        now = self._now_fn()
        holder_id = f"sync_{uuid.uuid4().hex[:10]}"
        lock = self._store.acquire_lock(holder_id, self._config.execution.lock_ttl_seconds)
        try:
            snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
            adapter = self._adapter_factory(snap.runtime.mode)
            rules, candles = self._fetch_sync_inputs(adapter)
            recon = reconcile_state(
                config=self._config,
                adapter=adapter,
                store=self._store,
                snapshot=snap,
                candles_by_symbol=candles,
                market_rules=rules,
                now_fn=self._now_fn,
            )
            lines = [
                f"Sync Complete ({snap.runtime.mode}) @ {now.strftime('%Y-%m-%d %H:%M UTC')}",
                f"Equity: {recon.equity_usdc:.2f} | Free: {recon.free_usdc:.2f} {self._config.exchange.quote_currency}",
                f"Cashflows Synced: {recon.synced_cashflows} | Stops Triggered: {len(recon.triggered_stops)}",
            ]
            if recon.mismatch_symbols:
                lines.append(f"Unresolved Balance Mismatches: {', '.join(recon.mismatch_symbols)}")
            if recon.alerts:
                lines.extend(f"- {a}" for a in recon.alerts)
            return "\n".join(lines)
        finally:
            self._store.release_lock(holder_id, lock.revision)

    def _cmd_resume(self, args: list[str]) -> str:
        now = self._now_fn()
        runtime, portfolio = self._store.load_runtime_and_portfolio()

        if not runtime.paused and not runtime.halted:
            return "Agent is already active (not paused or halted)."

        is_confirm = len(args) == 2 and args[0].lower() == "confirm"
        if runtime.halted and runtime.halt_type == "FINANCIAL":
            if not is_confirm:
                nonce, ttl = self._issue_confirmation_nonce(portfolio, "RESUME_REANCHOR", now)
                return (
                    f"FINANCIAL halt active ({runtime.halt_reason}). "
                    f"To re-anchor HWM & daily baseline to current equity and resume, send within {ttl}s:\n"
                    f"/resume confirm {nonce}"
                )

            err_msg = self._verify_confirmation_nonce(
                portfolio,
                "RESUME_REANCHOR",
                args[1],
                now,
                label="financial resume",
            )
            if err_msg is not None:
                return err_msg

            holder_id = f"resume_{uuid.uuid4().hex[:10]}"
            lock = self._store.acquire_lock(holder_id, self._config.execution.lock_ttl_seconds)
            try:
                lock_now = self._now_fn()
                fresh_snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
                if not fresh_snap.runtime.halted or fresh_snap.runtime.halt_type != "FINANCIAL":
                    return "Financial halt is no longer active."
                recheck_err = self._verify_confirmation_nonce(
                    fresh_snap.portfolio,
                    "RESUME_REANCHOR",
                    args[1],
                    lock_now,
                    label="financial resume",
                )
                if recheck_err is not None:
                    return recheck_err

                adapter = self._adapter_factory(fresh_snap.runtime.mode)
                rules, candles = self._fetch_sync_inputs(adapter)
                recon = reconcile_state(
                    config=self._config,
                    adapter=adapter,
                    store=self._store,
                    snapshot=fresh_snap,
                    candles_by_symbol=candles,
                    market_rules=rules,
                    now_fn=self._now_fn,
                )
                if recon.mismatch_symbols:
                    return (
                        f"Cannot resume: unresolved balance mismatches on {', '.join(recon.mismatch_symbols)}. "
                        f"Resolve on {self._exchange_label()} and run /sync first."
                    )
                self._store.update_portfolio_state(
                    recon.portfolio.revision,
                    hwm_usdc=recon.equity_usdc,
                    daily_baseline_usdc=recon.equity_usdc,
                    daily_baseline_at=midnight_utc(lock_now),
                    consecutive_errors=0,
                    clear_pending_confirm=True,
                )
                self._store.update_runtime_config(
                    recon.runtime.revision,
                    paused=False,
                    halted=False,
                    halt_type="NONE",
                    halt_reason="",
                )
                self._store.save_cycle(
                    CycleRecordDoc(
                        cycle_id=f"ovr_{lock_now.strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:6]}",
                        strategy_name=self._config.strategy.active_strategy,
                        candle_close_at=lock_now,
                        equity_usdc=recon.equity_usdc,
                        signals=[],
                        actions=[
                            {
                                "action": "OPERATOR_RESUME_REANCHOR",
                                "reanchored_equity_usdc": str(recon.equity_usdc),
                            }
                        ],
                        errors=[],
                        duration_ms=0,
                    )
                )
                return (
                    f"Resumed ({recon.runtime.mode}). HWM and daily baseline re-anchored to "
                    f"{recon.equity_usdc:.2f} {self._config.exchange.quote_currency}."
                )
            finally:
                self._store.release_lock(holder_id, lock.revision)

        # Normal unpause or OPERATIONAL halt recovery (keeps HWM & daily baseline intact).
        holder_id = f"resume_{uuid.uuid4().hex[:10]}"
        lock = self._store.acquire_lock(holder_id, self._config.execution.lock_ttl_seconds)
        try:
            fresh_snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
            adapter = self._adapter_factory(fresh_snap.runtime.mode)
            rules, candles = self._fetch_sync_inputs(adapter)
            recon = reconcile_state(
                config=self._config,
                adapter=adapter,
                store=self._store,
                snapshot=fresh_snap,
                candles_by_symbol=candles,
                market_rules=rules,
                now_fn=self._now_fn,
            )
            if recon.mismatch_symbols:
                return (
                    f"Cannot resume: unresolved balance mismatches on {', '.join(recon.mismatch_symbols)}. "
                    f"Resolve on {self._exchange_label()} and run /sync first."
                )
            if recon.circuit_breaker.halted and recon.circuit_breaker.halt_type == "FINANCIAL":
                return (
                    f"Cannot auto-resume: financial circuit breaker breached ({recon.circuit_breaker.halt_reason}). "
                    "Run /resume again to confirm HWM re-anchor."
                )
            self._store.update_portfolio_state(
                recon.portfolio.revision,
                consecutive_errors=0,
                clear_pending_confirm=True,
            )
            self._store.update_runtime_config(
                recon.runtime.revision,
                paused=False,
                halted=False,
                halt_type="NONE",
                halt_reason="",
            )
            return (
                f"Resumed ({recon.runtime.mode}). HWM ({recon.hwm_usdc:.2f}) and "
                f"daily baseline ({recon.daily_baseline_usdc:.2f}) kept intact."
            )
        finally:
            self._store.release_lock(holder_id, lock.revision)

    def _cmd_flatten(self, args: list[str]) -> str:
        now = self._now_fn()
        runtime, portfolio = self._store.load_runtime_and_portfolio()

        is_confirm = len(args) == 2 and args[0].lower() == "confirm"
        if not is_confirm:
            nonce, ttl = self._issue_confirmation_nonce(portfolio, "FLATTEN", now)
            return (
                f"CONFIRM EMERGENCY FLATTEN ({runtime.mode}): "
                "this cancels all Smart Orders, market-sells all open watchlist positions, and halts the bot.\n"
                f"Send within {ttl}s: /flatten confirm {nonce}"
            )

        err_msg = self._verify_confirmation_nonce(
            portfolio,
            "FLATTEN",
            args[1],
            now,
            label="flatten",
        )
        if err_msg is not None:
            return err_msg

        holder_id = f"flatten_{uuid.uuid4().hex[:10]}"
        lock = self._store.acquire_lock(holder_id, self._config.execution.lock_ttl_seconds)
        try:
            lock_now = self._now_fn()
            fresh_snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
            fresh_portfolio = fresh_snap.portfolio
            recheck_err = self._verify_confirmation_nonce(
                fresh_portfolio,
                "FLATTEN",
                args[1],
                lock_now,
                label="flatten",
            )
            if recheck_err is not None:
                return recheck_err

            self._store.update_portfolio_state(fresh_portfolio.revision, clear_pending_confirm=True)
            adapter = self._adapter_factory(fresh_snap.runtime.mode)
            res = execute_flatten(
                config=self._config,
                adapter=adapter,
                store=self._store,
                snapshot=fresh_snap,
            )
            return res.summary_text
        finally:
            self._store.release_lock(holder_id, lock.revision)

    def _run_live_fire_check(self) -> list[str]:
        watchlist = self._config.exchange.watchlist
        quote = self._config.exchange.quote_currency.upper()
        base_assets = [split_symbol(sym, quote)[0].upper() for sym in watchlist]

        market_rules: dict[str, MarketRules] = {}
        currency_health: dict[str, CurrencyHealth] = {}
        try:
            adapter = self._adapter_factory("SHADOW")
            market_rules = adapter.get_market_rules(watchlist)
            all_assets = list(dict.fromkeys([quote, *base_assets]))
            currency_health = adapter.get_currency_health(all_assets)
        except Exception:
            pass

        try:
            if self._news_fetcher_factory is not None:
                nf = self._news_fetcher_factory()
                news_by_asset = nf.fetch_for_assets(base_assets)
            else:
                with NewsFetcher(self._config.news) as nf:
                    news_by_asset = nf.fetch_for_assets(base_assets)

            gate = (
                self._veto_gate_factory()
                if self._veto_gate_factory is not None
                else LlmVetoGate(self._config.llm, api_key=self._secrets.gemini_api_key)
            )
            fire_res = gate.check_pairs_on_fire(
                symbols=watchlist,
                quote_currency=quote,
                market_rules=market_rules,
                currency_health=currency_health,
                news_by_asset=news_by_asset,
            )
            out = [f'Live "Is anything on fire?" ({fire_res.model_id}, {fire_res.latency_ms}ms):']
            for item in fire_res.assessments:
                flags = ", ".join(item.risk_flags) if item.risk_flags else "NONE"
                out.append(f"- {item.symbol}: {item.decision} ({flags}): {item.rationale}")
            return out
        except Exception as exc:
            return [f'Live "Is anything on fire?" check failed: {str(exc)[:_MAX_ERROR_SNIPPET_CHARS]}']

    def _cmd_llm(self) -> str:
        stats = self._store.get_llm_decision_stats(
            recent_limit=self._config.telegram.llm_history_limit,
            sample_limit=self._config.telegram.llm_stats_sample_limit,
        )
        if stats.total_sampled == 0:
            lines = ["No LLM veto decisions recorded yet."]
        else:
            veto_pct = (stats.veto_count / stats.total_sampled) * 100.0
            lines = [
                f"LLM Veto Rate (last {stats.total_sampled}): {stats.veto_count}/{stats.total_sampled} ({veto_pct:.1f}%)",
                f"Recent {len(stats.recent)} decisions:",
            ]
            for dec in stats.recent:
                flags = ", ".join(dec.risk_flags) if dec.risk_flags else "NONE"
                ts_str = dec.created_at.strftime("%m-%d %H:%M") if dec.created_at else "recent"
                lines.append(f"- [{ts_str}] {dec.symbol} {dec.decision} ({flags}): {dec.rationale}")
        lines.append("")
        lines.extend(self._run_live_fire_check())
        return "\n".join(lines)

    def _check_scheduler_health(
        self,
        latest_cycle: LatestCycleInfo | None,
        now: datetime,
    ) -> tuple[str, str]:
        if latest_cycle is None:
            return "WARN", "Scheduler: no cycles recorded yet"
        ref_dt = latest_cycle.created_at or latest_cycle.candle_close_at
        if ref_dt is None:
            return "WARN", f"Scheduler: cycle {latest_cycle.cycle_id} missing timestamp"
        age_seconds = max(0.0, (now - ref_dt).total_seconds())
        max_age_seconds = (
            self._config.telegram.health_cycle_max_age_multiplier
            * self._config.exchange.candle_interval_seconds
        )
        age_label = _format_age(age_seconds)
        detail = (
            f"Scheduler: last cycle {age_label} "
            f"(errors={latest_cycle.errors_count}, {latest_cycle.duration_ms}ms)"
        )
        if age_seconds > max_age_seconds or latest_cycle.errors_count > 0:
            return "WARN", detail
        return "OK", detail

    def _check_exchange_health(self, mode: str) -> tuple[str, str]:
        if mode == "UNKNOWN":
            return "WARN", "Exchange: skipped (runtime mode unavailable)"
        try:
            adapter = self._adapter_factory(mode)
            watchlist = self._config.exchange.watchlist
            quote = self._config.exchange.quote_currency.upper()
            rules = adapter.get_market_rules(watchlist)
            all_assets = [quote, *(r.base_asset.upper() for r in rules.values())]
            health = adapter.get_currency_health(list(dict.fromkeys(all_assets)))
            quote_health = health.get(quote)
            quote_ok = quote_health is not None and quote_health.trading_enabled

            tradable_count = 0
            for sym in watchlist:
                r = rules.get(sym)
                if r is None or not r.is_tradable:
                    continue
                base_h = health.get(r.base_asset.upper())
                if base_h is not None and base_h.trading_enabled:
                    tradable_count += 1

            auth_suffix = ""
            if mode != "SHADOW":
                adapter.get_balances()
                auth_suffix = ", auth OK"

            quote_label = "OK" if quote_ok else "DISABLED"
            detail = (
                f"Exchange: {self._exchange_label()} {tradable_count}/{len(watchlist)} pairs tradable, "
                f"quote {quote} {quote_label}{auth_suffix}"
            )
            if not quote_ok or tradable_count == 0:
                return "FAIL", detail
            if tradable_count < len(watchlist):
                return "WARN", detail
            return "OK", detail
        except Exception as exc:
            return "FAIL", f"Exchange: probe failed ({str(exc)[:_MAX_ERROR_SNIPPET_CHARS]})"

    def _check_news_health(self) -> tuple[str, str]:
        try:
            if self._news_fetcher_factory is not None:
                nf = self._news_fetcher_factory()
                news_res = nf.check_feeds()
            else:
                with NewsFetcher(self._config.news) as nf:
                    news_res = nf.check_feeds()
            total_feeds = len(self._config.news.feeds)
            ok_count = len(news_res.successful_feeds)
            if news_res.all_feeds_failed:
                return "FAIL", f"News: {ok_count}/{total_feeds} RSS feeds reachable (below minimum)"
            if news_res.failed_feeds:
                failed_names = ", ".join(sorted(news_res.failed_feeds))
                return "WARN", f"News: {ok_count}/{total_feeds} RSS feeds reachable (failed: {failed_names})"
            return "OK", f"News: {ok_count}/{total_feeds} RSS feeds reachable"
        except Exception as exc:
            return "FAIL", f"News: probe failed ({str(exc)[:_MAX_ERROR_SNIPPET_CHARS]})"

    def _check_llm_health(self) -> tuple[str, str]:
        try:
            gate = (
                self._veto_gate_factory()
                if self._veto_gate_factory is not None
                else LlmVetoGate(self._config.llm, api_key=self._secrets.gemini_api_key)
            )
            res = gate.health_check()
            if res.ok:
                return "OK", f"LLM: {res.model_id} OK ({res.latency_ms}ms)"
            return "FAIL", f"LLM: {res.model_id} FAIL ({res.error})"
        except Exception as exc:
            return "FAIL", f"LLM: {self._config.llm.model_id} FAIL ({str(exc)[:_MAX_ERROR_SNIPPET_CHARS]})"

    def _cmd_health(self) -> str:
        now = self._now_fn()
        checks: list[tuple[str, str]] = []
        mode = "UNKNOWN"

        try:
            runtime, portfolio = self._store.load_runtime_and_portfolio()
            latest_cycle = self._store.load_latest_cycle()
            mode = runtime.mode
            strat_label = self._config.strategy.active_strategy
            if self._config.strategy.mtf.enabled:
                strat_label = (
                    f"{strat_label} (MTF {self._config.strategy.mtf.regime_interval}"
                    f"->{self._config.exchange.candle_interval})"
                )

            if runtime.halted:
                rt_status = "FAIL"
                rt_state = f"HALTED ({runtime.halt_type}: {runtime.halt_reason})"
            elif runtime.paused:
                rt_status = "WARN"
                rt_state = "PAUSED"
            elif portfolio.consecutive_errors > 0:
                rt_status = "WARN"
                rt_state = "active"
            else:
                rt_status = "OK"
                rt_state = "active"
            checks.append(
                (
                    rt_status,
                    f"Runtime: {rt_state} | {strat_label} | errs={portfolio.consecutive_errors}",
                )
            )
            checks.append(self._check_scheduler_health(latest_cycle, now))
        except Exception as exc:
            msg = str(exc)[:_MAX_ERROR_SNIPPET_CHARS]
            checks.append(("FAIL", f"Runtime: Firestore read failed ({msg})"))
            checks.append(("FAIL", "Scheduler: unavailable (Firestore read failed)"))

        checks.append(self._check_exchange_health(mode))
        checks.append(self._check_news_health())
        checks.append(self._check_llm_health())

        statuses = {status for status, _ in checks}
        if "FAIL" in statuses:
            overall = "UNHEALTHY"
        elif "WARN" in statuses:
            overall = "DEGRADED"
        else:
            overall = "HEALTHY"

        lines = [f"Health: {overall} ({mode}) @ {now.strftime('%Y-%m-%d %H:%M UTC')}"]
        for status, detail in checks:
            lines.append(f"[{status}] {detail}")
        return "\n".join(lines)
