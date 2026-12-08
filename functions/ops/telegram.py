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

from adapters.base import Candle, ExchangeAdapter, MarketRules
from adapters.poloniex import ExchangeAPIError
from config import AgentConfig, TelegramConfig
from core.executor import execute_flatten
from core.reconciler import reconcile_state
from ops.clock import midnight_utc, utc_now
from ops.rate_limit import TokenBucketRateLimiter, compute_backoff_delay, parse_retry_after
from ops.secrets import OpsSecrets, SecretsError
from ops.store import CycleRecordDoc, FirestoreStore, StoreError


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
                last_err = f"Telegram HTTP 429: {resp.text[:200]}"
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
                last_err = f"Telegram HTTP {resp.status_code}: {resp.text[:200]}"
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
                raise TelegramAPIError(f"Telegram HTTP {resp.status_code}: {resp.text[:200]}")
            return

        raise TelegramAPIError(f"Telegram sendMessage failed after {attempts} attempts: {last_err}")

    def broadcast(self, chat_ids: frozenset[int], text: str) -> None:
        """Send an alert or heartbeat to all authorized operator chat IDs."""
        for chat_id in sorted(chat_ids):
            self.send_message(chat_id, text)


class TelegramWebhookHandler:
    """Authenticated webhook command router for /status, /pause, /resume, /sync, /flatten, /llm."""

    def __init__(
        self,
        *,
        config: AgentConfig,
        ops_secrets: OpsSecrets,
        store: FirestoreStore,
        adapter_factory: Callable[[str], ExchangeAdapter],
        telegram_client: TelegramClient,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        self._config = config
        self._secrets = ops_secrets
        self._store = store
        self._adapter_factory = adapter_factory
        self._tg = telegram_client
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
                2,
                end_time_ms=now_ms,
            )
            candles_by_sym[sym] = [c for c in raw if c.close_time_ms <= now_ms]
        return market_rules, candles_by_sym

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
        except (StoreError, ExchangeAPIError, SecretsError) as exc:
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
        return (
            "Unknown command. Available commands: "
            "/status, /pause, /resume, /sync, /flatten, /llm"
        )

    def _cmd_status(self) -> str:
        snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
        runtime = snap.runtime
        portfolio = snap.portfolio
        dd_pct = (
            ((portfolio.hwm_usdt - portfolio.equity_usdt) / portfolio.hwm_usdt) * Decimal("100")
            if portfolio.hwm_usdt > Decimal("0") and portfolio.equity_usdt < portfolio.hwm_usdt
            else Decimal("0")
        )
        lines = [
            f"Mode: {runtime.mode} | Strategy: {self._config.strategy.active_strategy}",
            f"Paused: {runtime.paused} | Halted: {runtime.halted} ({runtime.halt_type})",
        ]
        if runtime.halt_reason:
            lines.append(f"Halt Reason: {runtime.halt_reason}")
        if runtime.max_capital_override_usdt is not None:
            lines.append(
                f"Canary Cap: {runtime.max_capital_override_usdt:.2f} {self._config.exchange.quote_currency}"
            )
        lines.extend(
            [
                f"Equity: {portfolio.equity_usdt:.2f} | Free: {portfolio.free_usdt:.2f} {self._config.exchange.quote_currency}",
                f"HWM: {portfolio.hwm_usdt:.2f} | Drawdown: {dd_pct:.2f}% | Daily Base: {portfolio.daily_baseline_usdt:.2f}",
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
                f"Equity: {recon.equity_usdt:.2f} | Free: {recon.free_usdt:.2f} {self._config.exchange.quote_currency}",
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
                nonce = secrets.token_hex(4)
                ttl = self._config.execution.confirm_nonce_ttl_seconds
                self._store.update_portfolio_state(
                    portfolio.revision,
                    pending_confirm_action="RESUME_REANCHOR",
                    pending_confirm_nonce=nonce,
                    pending_confirm_started_at=now,
                    pending_confirm_duration_seconds=ttl,
                    pending_confirm_expires_at=now + timedelta(seconds=ttl),
                )
                return (
                    f"FINANCIAL halt active ({runtime.halt_reason}). "
                    f"To re-anchor HWM & daily baseline to current equity and resume, send within {ttl}s:\n"
                    f"/resume confirm {nonce}"
                )

            provided_nonce = args[1]
            if (
                portfolio.pending_confirm_action != "RESUME_REANCHOR"
                or not portfolio.pending_confirm_nonce
                or not hmac.compare_digest(
                    provided_nonce.encode("utf-8"),
                    portfolio.pending_confirm_nonce.encode("utf-8"),
                )
            ):
                return "Invalid or missing financial resume confirmation nonce."
            if portfolio.pending_confirm_expires_at is None or now > portfolio.pending_confirm_expires_at:
                self._store.update_portfolio_state(portfolio.revision, clear_pending_confirm=True)
                return "Confirmation nonce expired. Run /resume again to generate a new nonce."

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
                        "Resolve on Poloniex and run /sync first."
                    )
                self._store.update_portfolio_state(
                    recon.portfolio.revision,
                    hwm_usdt=recon.equity_usdt,
                    daily_baseline_usdt=recon.equity_usdt,
                    daily_baseline_at=midnight_utc(now),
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
                        cycle_id=f"ovr_{now.strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:6]}",
                        strategy_name=self._config.strategy.active_strategy,
                        candle_close_at=now,
                        equity_usdt=recon.equity_usdt,
                        signals=[],
                        actions=[
                            {
                                "action": "OPERATOR_RESUME_REANCHOR",
                                "reanchored_equity_usdt": str(recon.equity_usdt),
                            }
                        ],
                        errors=[],
                        duration_ms=0,
                    )
                )
                return (
                    f"Resumed ({recon.runtime.mode}). HWM and daily baseline re-anchored to "
                    f"{recon.equity_usdt:.2f} {self._config.exchange.quote_currency}."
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
                    "Resolve on Poloniex and run /sync first."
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
                f"Resumed ({recon.runtime.mode}). HWM ({recon.hwm_usdt:.2f}) and "
                f"daily baseline ({recon.daily_baseline_usdt:.2f}) kept intact."
            )
        finally:
            self._store.release_lock(holder_id, lock.revision)

    def _cmd_flatten(self, args: list[str]) -> str:
        now = self._now_fn()
        runtime, portfolio = self._store.load_runtime_and_portfolio()

        is_confirm = len(args) == 2 and args[0].lower() == "confirm"
        if not is_confirm:
            nonce = secrets.token_hex(4)
            ttl = self._config.execution.confirm_nonce_ttl_seconds
            self._store.update_portfolio_state(
                portfolio.revision,
                pending_confirm_action="FLATTEN",
                pending_confirm_nonce=nonce,
                pending_confirm_started_at=now,
                pending_confirm_duration_seconds=ttl,
                pending_confirm_expires_at=now + timedelta(seconds=ttl),
            )
            return (
                f"CONFIRM EMERGENCY FLATTEN ({runtime.mode}): "
                "this cancels all Smart Orders, market-sells all open watchlist positions, and halts the bot.\n"
                f"Send within {ttl}s: /flatten confirm {nonce}"
            )

        provided_nonce = args[1]
        if (
            portfolio.pending_confirm_action != "FLATTEN"
            or not portfolio.pending_confirm_nonce
            or not hmac.compare_digest(
                provided_nonce.encode("utf-8"),
                portfolio.pending_confirm_nonce.encode("utf-8"),
            )
        ):
            return "Invalid or missing flatten confirmation nonce."
        if portfolio.pending_confirm_expires_at is None or now > portfolio.pending_confirm_expires_at:
            self._store.update_portfolio_state(portfolio.revision, clear_pending_confirm=True)
            return "Flatten confirmation nonce expired. Run /flatten again to generate a new nonce."

        holder_id = f"flatten_{uuid.uuid4().hex[:10]}"
        lock = self._store.acquire_lock(holder_id, self._config.execution.lock_ttl_seconds)
        try:
            fresh_snap = self._store.load_cycle_snapshot(self._config.exchange.watchlist)
            fresh_portfolio = fresh_snap.portfolio
            if (
                fresh_portfolio.pending_confirm_action != "FLATTEN"
                or not fresh_portfolio.pending_confirm_nonce
                or not hmac.compare_digest(
                    provided_nonce.encode("utf-8"),
                    fresh_portfolio.pending_confirm_nonce.encode("utf-8"),
                )
            ):
                return "Invalid or missing flatten confirmation nonce."
            if (
                fresh_portfolio.pending_confirm_expires_at is None
                or now > fresh_portfolio.pending_confirm_expires_at
            ):
                self._store.update_portfolio_state(fresh_portfolio.revision, clear_pending_confirm=True)
                return "Flatten confirmation nonce expired. Run /flatten again to generate a new nonce."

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

    def _cmd_llm(self) -> str:
        stats = self._store.get_llm_decision_stats(
            recent_limit=self._config.telegram.llm_history_limit,
            sample_limit=self._config.telegram.llm_stats_sample_limit,
        )
        if stats.total_sampled == 0:
            return "No LLM veto decisions recorded yet."
        veto_pct = (stats.veto_count / stats.total_sampled) * 100.0
        lines = [
            f"LLM Veto Rate (last {stats.total_sampled}): {stats.veto_count}/{stats.total_sampled} ({veto_pct:.1f}%)",
            f"Recent {len(stats.recent)} decisions:",
        ]
        for dec in stats.recent:
            flags = ", ".join(dec.risk_flags) if dec.risk_flags else "NONE"
            ts_str = dec.created_at.strftime("%m-%d %H:%M") if dec.created_at else "recent"
            lines.append(f"- [{ts_str}] {dec.symbol} {dec.decision} ({flags}): {dec.rationale}")
        return "\n".join(lines)
