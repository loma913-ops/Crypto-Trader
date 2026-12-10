"""Unit tests for authenticated Telegram webhook, allowlists, and two-step confirmations."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
from typing import Any, Callable, Sequence
import httpx

from adapters.base import Balance, Candle, CurrencyHealth, MarketRules, OrderBookTop, OrderFill
from config import load_config
from llm.news_fetcher import NewsFetchResult
from llm.veto_gate import FireCheckResult, LlmHealthCheckResult, PairFireAssessment
from ops.secrets import OpsSecrets
from ops.store import CycleRecordDoc, FirestoreStore, LlmDecisionDoc, PositionEventDoc
from ops.telegram import TelegramClient, TelegramWebhookHandler
from tests.fakes import FakeFirestoreClient


class _TgMockAdapter:
    def __init__(self, now: datetime) -> None:
        self._now = now
        self.balances = {"USDC": Balance("USDC", Decimal("300"), Decimal("0")), "BTC": Balance("BTC", Decimal("0.001"), Decimal("0"))}
        self.sold: list[str] = []
        self.fail_balances = False
        self.degraded_symbols: set[str] = set()

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        return {
            s: MarketRules(
                s,
                s.split("_")[0],
                "USDC",
                2,
                6,
                Decimal("1"),
                Decimal("0.0001"),
                "MAINTENANCE" if s in self.degraded_symbols else "NORMAL",
            )
            for s in symbols
        }

    def get_currency_health(self, assets: Sequence[str]) -> dict[str, CurrencyHealth]:
        return {a: CurrencyHealth(a, True, True, True, "NORMAL") for a in assets}

    def get_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> list[Candle]:
        close_ms = int((self._now - timedelta(minutes=1)).timestamp() * 1000)
        return [Candle(close_ms - 14400000, close_ms, Decimal("100000"), Decimal("100000"), Decimal("100000"), Decimal("100000"), Decimal("1"), Decimal("100000"))]

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        return OrderBookTop(symbol, Decimal("100000"), Decimal("1"), Decimal("100100"), Decimal("1"), 1700000000000)

    def get_balances(self) -> dict[str, Balance]:
        if self.fail_balances:
            raise RuntimeError("Invalid Kraken API signature")
        return dict(self.balances)

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[Any]:
        return []

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        self.sold.append(symbol)
        self.balances["BTC"] = Balance("BTC", Decimal("0"), Decimal("0"))
        self.balances["USDC"] = Balance("USDC", Decimal("400"), Decimal("0"))
        return OrderFill("m1", client_order_id, symbol, side, quantity, Decimal("100000"), Decimal("0.2"), "USDC", "FILLED")

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        return None

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        return None

    def list_open_stop_orders(self) -> list[Any]:
        return []

    def get_stop_order(self, smart_order_id: str) -> None:
        return None


def _setup_handler(
    clock: list[datetime],
    *,
    news_fetcher_factory: Callable[[], Any] | None = None,
    veto_gate_factory: Callable[[], Any] | None = None,
) -> tuple[Any, FakeFirestoreClient, FirestoreStore, _TgMockAdapter, TelegramWebhookHandler, list[tuple[int, str]]]:
    cfg = load_config()
    db = FakeFirestoreClient(clock_fn=lambda: clock[0])
    store = FirestoreStore(db, now_fn=lambda: clock[0])
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdc=Decimal("400.00"),
    )
    ops_secrets = OpsSecrets(
        telegram_bot_token="bot_tok",
        telegram_webhook_secret="wh_secret_123",
        telegram_allowed_chat_ids=frozenset({111}),
        telegram_allowed_user_ids=frozenset({222}),
        gemini_api_key="gem_key",
    )
    sent_messages: list[tuple[int, str]] = []

    def tg_transport(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        sent_messages.append((body["chat_id"], body["text"]))
        return httpx.Response(200, json={"ok": True})

    tg_http = httpx.Client(base_url="https://api.telegram.org", transport=httpx.MockTransport(tg_transport))
    tg_client = TelegramClient(cfg.telegram, bot_token=ops_secrets.telegram_bot_token, http_client=tg_http)
    adapter = _TgMockAdapter(clock[0])

    handler = TelegramWebhookHandler(
        config=cfg,
        ops_secrets=ops_secrets,
        store=store,
        adapter_factory=lambda mode: adapter,
        telegram_client=tg_client,
        news_fetcher_factory=news_fetcher_factory,
        veto_gate_factory=veto_gate_factory,
        now_fn=lambda: clock[0],
    )
    return cfg, db, store, adapter, handler, sent_messages


def _msg_body(text: str, *, chat_id: int = 111, user_id: int = 222) -> bytes:
    return json.dumps({"message": {"chat": {"id": chat_id}, "from": {"id": user_id}, "text": text}}).encode("utf-8")


def test_webhook_rejects_bad_auth_and_oversized_payload() -> None:
    clock = [datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)]
    cfg, _, _, _, handler, _ = _setup_handler(clock)

    assert handler.handle_request(method="GET", headers={}, raw_body=b"")[0] == 405
    assert handler.handle_request(
        method="POST",
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
        raw_body=_msg_body("/status"),
    )[0] == 403
    assert handler.handle_request(
        method="POST",
        headers={"X-Telegram-Bot-Api-Secret-Token": "non_ascii_\u00e9"},
        raw_body=_msg_body("/status"),
    )[0] == 403
    assert handler.handle_request(
        method="POST",
        headers={"X-Telegram-Bot-Api-Secret-Token": "wh_secret_123"},
        raw_body=_msg_body("/status", chat_id=999),
    )[0] == 403
    assert handler.handle_request(
        method="POST",
        headers={"X-Telegram-Bot-Api-Secret-Token": "wh_secret_123"},
        raw_body=b"x" * (cfg.telegram.max_webhook_payload_bytes + 1),
    )[0] == 413


def test_telegram_commands_status_pause_resume_sync_flatten_llm() -> None:
    clock = [datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)]
    cfg, _, store, adapter, handler, sent = _setup_handler(clock)
    hdrs = {"x-telegram-bot-api-secret-token": "wh_secret_123"}

    # Open a BTC position in store matching adapter's 0.001 BTC balance.
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    store.upsert_position_and_event(
        "BTC_USDC",
        snap.positions["BTC_USDC"].revision,
        status="OPEN",
        strategy_name="supertrend_rsi",
        qty=Decimal("0.001"),
        entry_price=Decimal("100000"),
        entry_fee_usdc=Decimal("0.2"),
        entry_at=clock[0],
        smart_order_id="stp_1",
        stop_price=Decimal("94000"),
        initial_stop_price=Decimal("94000"),
        cooldown_until_candle_at=None,
        event=PositionEventDoc("ev_init", "ENTRY_OPENED", "supertrend_rsi", "", Decimal("0.001"), Decimal("100000"), Decimal("0.2"), Decimal("0"), "stp_1", "cid_1"),
    )

    assert handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/status"))[0] == 200
    assert cfg.strategy.active_strategy in sent[-1][1]
    assert "BTC_USDC: OPEN" in sent[-1][1]

    # /pause and normal /resume
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/pause"))
    assert store.load_runtime_config().paused is True
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/resume"))
    assert store.load_runtime_config().paused is False

    # Financial halt requires two-step /resume confirm <nonce>
    snap_fin = store.load_cycle_snapshot(cfg.exchange.watchlist)
    store.update_runtime_config(snap_fin.runtime.revision, halted=True, halt_type="FINANCIAL", halt_reason="MaxDD")
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/resume"))
    m = re.search(r"/resume confirm ([0-9a-f]+)", sent[-1][1])
    assert m is not None
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body(f"/resume confirm {m.group(1)}"))
    assert store.load_runtime_config().halted is False

    # /sync
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/sync"))
    assert "Sync Complete" in sent[-1][1]

    # /llm
    store.save_llm_decision(
        LlmDecisionDoc("d1", "supertrend_rsi", "BTC_USDC", "gemini-3.8-flash", "h", "ok=4,failed=0", "{}", [], "APPROVE", [], "All clear.", 100, 20, 120)
    )
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/llm"))
    assert "LLM Veto Rate" in sent[-1][1]
    assert "APPROVE" in sent[-1][1]

    # /flatten two-step confirmation
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/flatten"))
    m_flt = re.search(r"/flatten confirm ([0-9a-f]+)", sent[-1][1])
    assert m_flt is not None
    assert handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body(f"/flatten confirm {m_flt.group(1)}"))[0] == 200
    assert adapter.sold == ["BTC_USDC"]
    assert store.load_runtime_config().halted is True

    # Non-ASCII nonce on /flatten confirm must return clean invalid-nonce reply instead of crashing.
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/flatten"))
    status_non_ascii, _ = handler.handle_request(
        method="POST",
        headers=hdrs,
        raw_body=_msg_body("/flatten confirm non_ascii_\u00e9"),
    )
    assert status_non_ascii == 200
    assert "Invalid or missing flatten confirmation nonce" in sent[-1][1]


class _FakeNewsProbe:
    def __init__(self, result: NewsFetchResult) -> None:
        self._result = result

    def check_feeds(self) -> NewsFetchResult:
        return self._result


class _FakeLlmProbe:
    def __init__(self, result: LlmHealthCheckResult) -> None:
        self._result = result

    def health_check(self) -> LlmHealthCheckResult:
        return self._result


def test_telegram_health_command_healthy_degraded_unhealthy_and_readonly() -> None:
    clock = [datetime(2026, 12, 8, 10, 15, tzinfo=timezone.utc)]
    news_state = [
        NewsFetchResult((), ("CoinDesk", "Cointelegraph", "Decrypt", "The Block"), {}, all_feeds_failed=False)
    ]
    llm_state = [LlmHealthCheckResult(ok=True, model_id="gemini-3.8-flash", latency_ms=145)]

    cfg, db, store, adapter, handler, sent = _setup_handler(
        clock,
        news_fetcher_factory=lambda: _FakeNewsProbe(news_state[0]),
        veto_gate_factory=lambda: _FakeLlmProbe(llm_state[0]),
    )
    hdrs = {"x-telegram-bot-api-secret-token": "wh_secret_123"}

    # Save a fresh cycle at 10:01 UTC (14 minutes before clock)
    clock_cycle = datetime(2026, 12, 8, 10, 1, tzinfo=timezone.utc)
    orig_clock = clock[0]
    clock[0] = clock_cycle
    store.save_cycle(
        CycleRecordDoc(
            cycle_id="cyc_1001",
            strategy_name="supertrend_rsi",
            candle_close_at=clock_cycle,
            equity_usdc=Decimal("400.00"),
            signals=[],
            actions=[],
            errors=[],
            duration_ms=420,
        )
    )
    clock[0] = orig_clock

    # 1. HEALTHY state + verify strictly 0 Firestore writes
    docs_before = deepcopy(db._docs)
    status, _ = handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/health"))
    assert status == 200
    assert db._docs == docs_before
    reply_ok = sent[-1][1]
    assert "Health: HEALTHY (SHADOW)" in reply_ok
    assert f"[OK] Runtime: active | {cfg.strategy.active_strategy} (MTF HOUR_4->HOUR_1) | errs=0" in reply_ok
    assert "[OK] Scheduler: last cycle 14m ago (errors=0, 420ms)" in reply_ok
    assert "[OK] Exchange: Kraken 4/4 pairs tradable, quote USDC OK" in reply_ok
    assert "[OK] News: 4/4 RSS feeds reachable" in reply_ok
    assert "[OK] LLM: gemini-3.8-flash OK (145ms)" in reply_ok

    # 2. DEGRADED state (stale cycle + partial RSS failure + 1 degraded pair)
    clock[0] = clock_cycle + timedelta(hours=3)
    adapter.degraded_symbols = {"LINK_USDC"}
    news_state[0] = NewsFetchResult(
        (),
        ("CoinDesk", "Cointelegraph", "Decrypt"),
        {"The Block": "HTTP 503"},
        all_feeds_failed=False,
    )
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/health"))
    reply_warn = sent[-1][1]
    assert "Health: DEGRADED (SHADOW)" in reply_warn
    assert "[WARN] Scheduler:" in reply_warn
    assert "[WARN] Exchange: Kraken 3/4 pairs tradable" in reply_warn
    assert "[WARN] News: 3/4 RSS feeds reachable (failed: The Block)" in reply_warn

    # 3. UNHEALTHY state (LLM error + CANARY private auth failure)
    adapter.degraded_symbols = set()
    adapter.fail_balances = True
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    store.update_runtime_config(snap.runtime.revision, mode="CANARY")
    llm_state[0] = LlmHealthCheckResult(
        ok=False,
        model_id="gemini-3.8-flash",
        latency_ms=80,
        error="404 model not found",
    )
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/health"))
    reply_fail = sent[-1][1]
    assert "Health: UNHEALTHY (CANARY)" in reply_fail
    assert "[FAIL] Exchange: probe failed (Invalid Kraken API signature)" in reply_fail
    assert "[FAIL] LLM: gemini-3.8-flash FAIL (404 model not found)" in reply_fail


def test_telegram_resume_confirm_rechecks_nonce_and_halt_under_lock() -> None:
    clock = [datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)]
    cfg, _, store, adapter, handler, sent = _setup_handler(clock)
    adapter.balances = {"USDC": Balance("USDC", Decimal("400"), Decimal("0"))}
    hdrs = {"x-telegram-bot-api-secret-token": "wh_secret_123"}

    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    store.update_runtime_config(snap.runtime.revision, halted=True, halt_type="FINANCIAL", halt_reason="MaxDD")
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/resume"))
    m = re.search(r"/resume confirm ([0-9a-f]+)", sent[-1][1])
    assert m is not None
    nonce = m.group(1)

    # First confirm succeeds; replaying the exact same nonce after halt cleared returns already active.
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body(f"/resume confirm {nonce}"))
    assert store.load_runtime_config().halted is False

    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body(f"/resume confirm {nonce}"))
    assert "already active" in sent[-1][1]

    # If halt is active again, a previously expired nonce (even after lock re-check) is rejected.
    snap2 = store.load_cycle_snapshot(cfg.exchange.watchlist)
    store.update_runtime_config(snap2.runtime.revision, halted=True, halt_type="FINANCIAL", halt_reason="MaxDD")
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/resume"))
    m2 = re.search(r"/resume confirm ([0-9a-f]+)", sent[-1][1])
    assert m2 is not None
    clock[0] = clock[0] + timedelta(seconds=cfg.execution.confirm_nonce_ttl_seconds + 5)
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body(f"/resume confirm {m2.group(1)}"))
    assert "expired" in sent[-1][1].lower()
    assert store.load_runtime_config().halted is True


class _FakeNewsMultiProbe:
    def __init__(self, by_asset: dict[str, NewsFetchResult]) -> None:
        self._by_asset = by_asset
        self.called_assets: list[str] = []

    def fetch_for_assets(self, base_assets: Sequence[str]) -> dict[str, NewsFetchResult]:
        self.called_assets = list(base_assets)
        return {a.upper(): self._by_asset[a.upper()] for a in base_assets}


class _FakeLlmFireProbe:
    def __init__(self, result: FireCheckResult) -> None:
        self._result = result
        self.called_symbols: list[str] = []

    def check_pairs_on_fire(
        self,
        *,
        symbols: Sequence[str],
        quote_currency: str,
        market_rules: Any,
        currency_health: Any,
        news_by_asset: Any,
    ) -> FireCheckResult:
        self.called_symbols = list(symbols)
        return self._result


def test_telegram_llm_command_preserves_history_and_runs_fire_check() -> None:
    clock = [datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)]
    ok_news = NewsFetchResult(
        headlines=(),
        successful_feeds=("CoinDesk",),
        failed_feeds={},
        all_feeds_failed=False,
    )
    news_probe = _FakeNewsMultiProbe({a: ok_news for a in ("BTC", "ETH", "SOL", "LINK")})
    fire_probe = _FakeLlmFireProbe(
        FireCheckResult(
            assessments=(
                PairFireAssessment("BTC_USDC", "APPROVE", (), "No BTC or venue issues."),
                PairFireAssessment("ETH_USDC", "APPROVE", (), "Routine market noise."),
                PairFireAssessment("SOL_USDC", "VETO", ("EXPLOIT_HACK",), "Reported Solana bridge exploit."),
                PairFireAssessment("LINK_USDC", "APPROVE", (), "All clear."),
            ),
            model_id="gemini-3.8-flash",
            latency_ms=145,
        )
    )
    cfg, _, store, _, handler, sent = _setup_handler(
        clock,
        news_fetcher_factory=lambda: news_probe,
        veto_gate_factory=lambda: fire_probe,
    )
    hdrs = {"x-telegram-bot-api-secret-token": "wh_secret_123"}

    # 1. No recorded decisions yet: preserves exact empty message + appends live fire check for all pairs.
    assert handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/llm"))[0] == 200
    reply_empty = sent[-1][1]
    assert reply_empty.startswith("No LLM veto decisions recorded yet.")
    assert 'Live "Is anything on fire?" (gemini-3.8-flash, 145ms):' in reply_empty
    for sym in cfg.exchange.watchlist:
        assert f"- {sym}:" in reply_empty
    assert "- SOL_USDC: VETO (EXPLOIT_HACK): Reported Solana bridge exploit." in reply_empty
    assert fire_probe.called_symbols == list(cfg.exchange.watchlist)
    assert news_probe.called_assets == ["BTC", "ETH", "SOL", "LINK"]

    # 2. With recorded decisions: preserves existing veto rate & recent decisions + appends live fire check.
    store.save_llm_decision(
        LlmDecisionDoc("d1", "custom", "BTC_USDC", "gemini-3.8-flash", "h", "ok=4,failed=0", "{}", [], "APPROVE", [], "All clear.", 100, 20, 120)
    )
    assert handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/llm"))[0] == 200
    reply_hist = sent[-1][1]
    assert "LLM Veto Rate (last 1): 0/1 (0.0%)" in reply_hist
    assert "- [recent] BTC_USDC APPROVE (NONE): All clear." in reply_hist or "BTC_USDC APPROVE (NONE): All clear." in reply_hist
    assert 'Live "Is anything on fire?" (gemini-3.8-flash, 145ms):' in reply_hist
    assert "- BTC_USDC: APPROVE (NONE): No BTC or venue issues." in reply_hist
