"""Unit tests for authenticated Telegram webhook, allowlists, and two-step confirmations."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import re
import httpx

from adapters.base import Balance, Candle, CurrencyHealth, MarketRules, OrderBookTop, OrderFill
from config import load_config
from ops.secrets import OpsSecrets
from ops.store import FirestoreStore, LlmDecisionDoc, PositionEventDoc
from ops.telegram import TelegramClient, TelegramWebhookHandler
from tests.fakes import FakeFirestoreClient


class _TgMockAdapter:
    def __init__(self, now: datetime) -> None:
        self._now = now
        self.balances = {"USDT": Balance("USDT", Decimal("300"), Decimal("0")), "BTC": Balance("BTC", Decimal("0.001"), Decimal("0"))}
        self.sold: list[str] = []

    def get_market_rules(self, symbols):
        return {s: MarketRules(s, s.split("_")[0], "USDT", 2, 6, Decimal("1"), Decimal("0.0001"), "NORMAL") for s in symbols}

    def get_currency_health(self, assets):
        return {a: CurrencyHealth(a, True, True, True, "NORMAL") for a in assets}

    def get_candles(self, symbol, interval, limit, start_time_ms=None, end_time_ms=None):
        close_ms = int((self._now - timedelta(minutes=1)).timestamp() * 1000)
        return [Candle(close_ms - 14400000, close_ms, Decimal("100000"), Decimal("100000"), Decimal("100000"), Decimal("100000"), Decimal("1"), Decimal("100000"))]

    def get_orderbook_top(self, symbol):
        return OrderBookTop(symbol, Decimal("100000"), Decimal("1"), Decimal("100100"), Decimal("1"), 1700000000000)

    def get_balances(self):
        return dict(self.balances)

    def get_wallet_activity(self, start_time_ms, end_time_ms):
        return []

    def place_market_order(self, symbol, side, quantity, client_order_id):
        self.sold.append(symbol)
        self.balances["BTC"] = Balance("BTC", Decimal("0"), Decimal("0"))
        self.balances["USDT"] = Balance("USDT", Decimal("400"), Decimal("0"))
        return OrderFill("m1", client_order_id, symbol, side, quantity, Decimal("100000"), Decimal("0.2"), "USDT", "FILLED")

    def cancel_all_open_orders(self, symbols=None):
        return None

    def cancel_all_stop_orders(self, symbols=None):
        return None

    def list_open_stop_orders(self):
        return []

    def get_stop_order(self, smart_order_id):
        return None


def _setup_handler(clock: list[datetime]):
    cfg = load_config()
    db = FakeFirestoreClient(clock_fn=lambda: clock[0])
    store = FirestoreStore(db, now_fn=lambda: clock[0])
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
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
        now_fn=lambda: clock[0],
    )
    return cfg, store, adapter, handler, sent_messages


def _msg_body(text: str, *, chat_id: int = 111, user_id: int = 222) -> bytes:
    return json.dumps({"message": {"chat": {"id": chat_id}, "from": {"id": user_id}, "text": text}}).encode("utf-8")


def test_webhook_rejects_bad_auth_and_oversized_payload() -> None:
    clock = [datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)]
    cfg, _, _, handler, _ = _setup_handler(clock)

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
    cfg, store, adapter, handler, sent = _setup_handler(clock)
    hdrs = {"x-telegram-bot-api-secret-token": "wh_secret_123"}

    # Open a BTC position in store matching adapter's 0.001 BTC balance.
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    store.upsert_position_and_event(
        "BTC_USDT",
        snap.positions["BTC_USDT"].revision,
        status="OPEN",
        strategy_name="supertrend_rsi",
        qty=Decimal("0.001"),
        entry_price=Decimal("100000"),
        entry_fee_usdt=Decimal("0.2"),
        entry_at=clock[0],
        smart_order_id="stp_1",
        stop_price=Decimal("94000"),
        initial_stop_price=Decimal("94000"),
        cooldown_until_candle_at=None,
        event=PositionEventDoc("ev_init", "ENTRY_OPENED", "supertrend_rsi", "", Decimal("0.001"), Decimal("100000"), Decimal("0.2"), Decimal("0"), "stp_1", "cid_1"),
    )

    assert handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/status"))[0] == 200
    assert "supertrend_rsi" in sent[-1][1]
    assert "BTC_USDT: OPEN" in sent[-1][1]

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
        LlmDecisionDoc("d1", "supertrend_rsi", "BTC_USDT", "gemini-3.8-flash", "h", "ok=4,failed=0", "{}", [], "APPROVE", [], "All clear.", 100, 20, 120)
    )
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/llm"))
    assert "LLM Veto Rate" in sent[-1][1]
    assert "APPROVE" in sent[-1][1]

    # /flatten two-step confirmation
    handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body("/flatten"))
    m_flt = re.search(r"/flatten confirm ([0-9a-f]+)", sent[-1][1])
    assert m_flt is not None
    assert handler.handle_request(method="POST", headers=hdrs, raw_body=_msg_body(f"/flatten confirm {m_flt.group(1)}"))[0] == 200
    assert adapter.sold == ["BTC_USDT"]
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
