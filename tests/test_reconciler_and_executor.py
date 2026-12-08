"""Integration tests for reconciler, dust boundary, cashflow HWM, and cycle executor."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import pytest

from adapters.base import (
    Balance,
    Candle,
    CurrencyHealth,
    MarketRules,
    OrderBookTop,
    OrderFill,
    StopOrder,
    WalletActivity,
)
from config import load_config
from core.executor import run_trading_cycle
from core.reconciler import reconcile_state
from core.strategies.base import EntryCandidate, ExitSignal
from llm.news_fetcher import NewsFetchResult
from llm.veto_gate import VetoOutcome
from ops.store import FirestoreStore
from tests.fakes import FakeFirestoreClient


def _make_candles(count: int = 210, *, close_price: Decimal = Decimal("100"), start_dt: datetime | None = None) -> list[Candle]:
    base_dt = start_dt or datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    out: list[Candle] = []
    for idx in range(count):
        open_dt = base_dt + timedelta(hours=4 * idx)
        close_dt = open_dt + timedelta(hours=4) - timedelta(milliseconds=1)
        out.append(
            Candle(
                open_time_ms=int(open_dt.timestamp() * 1000),
                close_time_ms=int(close_dt.timestamp() * 1000),
                open=close_price,
                high=close_price + Decimal("2"),
                low=close_price - Decimal("2"),
                close=close_price,
                volume=Decimal("100"),
                quote_volume=Decimal("10000"),
            )
        )
    return out


class _MockExchange:
    def __init__(self, *, balances: dict[str, Balance], candles: dict[str, list[Candle]]) -> None:
        self.balances = balances
        self.candles = candles
        self.stops: dict[str, StopOrder] = {}
        self.activities: list[WalletActivity] = []
        self.book_price = Decimal("100")
        self.fill_qty_override: Decimal | None = None
        self.sell_fill_qty_override: Decimal | None = None
        self.fail_create_stop = False
        self.canceled_open_orders = False
        self.market_sells: list[tuple[str, Decimal]] = []

    def get_market_rules(self, symbols):
        return {
            s: MarketRules(s, s.split("_")[0], "USDT", 2, 6, Decimal("1"), Decimal("0.0001"), "NORMAL")
            for s in symbols
        }

    def get_currency_health(self, assets):
        return {a: CurrencyHealth(a, True, True, True, "NORMAL") for a in assets}

    def get_candles(self, symbol, interval, limit, start_time_ms=None, end_time_ms=None):
        return self.candles[symbol][-limit:]

    def get_orderbook_top(self, symbol):
        return OrderBookTop(symbol, self.book_price - Decimal("0.1"), Decimal("10"), self.book_price, Decimal("10"), 1700000000000)

    def get_balances(self):
        return dict(self.balances)

    def get_wallet_activity(self, start_time_ms, end_time_ms):
        return list(self.activities)

    def place_ioc_limit_order(self, symbol, side, quantity, limit_price, client_order_id):
        if side == "BUY" and self.fill_qty_override is not None:
            qty = self.fill_qty_override
        elif side == "SELL" and self.sell_fill_qty_override is not None:
            qty = self.sell_fill_qty_override
        else:
            qty = quantity
        return OrderFill("ord_1", client_order_id, symbol, side, qty, self.book_price, Decimal("0.1"), "USDT", "FILLED")

    def place_market_order(self, symbol, side, quantity, client_order_id):
        if side == "SELL":
            self.market_sells.append((symbol, quantity))
        qty = self.sell_fill_qty_override if (side == "SELL" and self.sell_fill_qty_override is not None) else quantity
        return OrderFill("ord_m", client_order_id, symbol, side, qty, self.book_price, Decimal("0.1"), "USDT", "FILLED")

    def create_stop_order(self, symbol, side, quantity, stop_price, client_order_id):
        if self.fail_create_stop:
            raise RuntimeError("Poloniex smartorders 500")
        stp = StopOrder("stp_new", client_order_id, symbol, side, quantity, stop_price, "PENDING")
        self.stops["stp_new"] = stp
        return stp

    def replace_stop_order(self, smart_order_id, new_stop_price, client_order_id):
        old = self.stops[smart_order_id]
        stp = StopOrder("stp_rat", client_order_id, old.symbol, old.side, old.quantity, new_stop_price, "PENDING")
        self.stops.pop(smart_order_id, None)
        self.stops["stp_rat"] = stp
        return stp

    def cancel_stop_order(self, smart_order_id):
        self.stops.pop(smart_order_id, None)

    def cancel_all_open_orders(self, symbols=None):
        self.canceled_open_orders = True

    def cancel_all_stop_orders(self, symbols=None):
        self.stops.clear()

    def list_open_stop_orders(self):
        return [s for s in self.stops.values() if s.state == "PENDING"]

    def get_stop_order(self, smart_order_id):
        return self.stops.get(smart_order_id)


class _StubNewsFetcher:
    def fetch_for_asset(self, base_asset: str) -> NewsFetchResult:
        return NewsFetchResult((), ("CoinDesk",), {}, all_feeds_failed=False)


class _StubVetoGate:
    def __init__(self, decision: str = "APPROVE") -> None:
        self._decision = decision

    def evaluate(self, **kwargs) -> VetoOutcome:
        return VetoOutcome(
            decision=self._decision,
            confidence=0.9,
            risk_flags=() if self._decision == "APPROVE" else ("EXCHANGE_INCIDENT",),
            rationale="Stubbed decision.",
            prompt_hash="hash",
            feed_status="ok=1,failed=0",
            setup_json="{}",
            headlines=(),
            tokens_in=50,
            tokens_out=10,
            latency_ms=10,
            model_id="gemini-3.8-flash",
        )


def test_reconciler_dust_vs_unexplained_balance_and_cashflow_hwm() -> None:
    cfg = load_config()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    # Switch runtime to CANARY to verify wallet activity cashflow adjustment.
    store.update_runtime_config(snap.runtime.revision, mode="CANARY")
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)

    candles = {s: _make_candles(10) for s in cfg.exchange.watchlist}
    # Sub-minAmount BTC dust (0.005 * 100 = 0.50 < 1.00) must be ignored for phantom check!
    ex = _MockExchange(
        balances={
            "USDT": Balance("USDT", Decimal("300.00"), Decimal("0")),
            "BTC": Balance("BTC", Decimal("0.005"), Decimal("0")),
        },
        candles=candles,
    )
    ex.activities = [
        WalletActivity("wd_1", "WITHDRAWAL", "USDT", Decimal("100.00"), "COMPLETED", int(now.timestamp() * 1000))
    ]
    rules = ex.get_market_rules(cfg.exchange.watchlist)
    recon = reconcile_state(
        config=cfg,
        adapter=ex,
        store=store,
        snapshot=snap,
        candles_by_symbol=candles,
        market_rules=rules,
        now_fn=lambda: now,
    )
    assert recon.mismatch_symbols == ()
    assert recon.synced_cashflows == 1
    assert recon.hwm_usdt == Decimal("300.50")  # max(400 - 100, 300.50)
    assert recon.halted_now is False

    # Now introduce >= minAmount unexplained ETH balance -> HALTED_SOFT!
    ex.balances["ETH"] = Balance("ETH", Decimal("0.5"), Decimal("0"))
    snap2 = store.load_cycle_snapshot(cfg.exchange.watchlist)
    recon2 = reconcile_state(
        config=cfg,
        adapter=ex,
        store=store,
        snapshot=snap2,
        candles_by_symbol=candles,
        market_rules=rules,
        now_fn=lambda: now,
    )
    assert recon2.mismatch_symbols == ("ETH_USDT",)
    assert recon2.halted_now is True
    assert recon2.runtime.halted is True
    assert ex.canceled_open_orders is True


class _StubStrategy:
    name = "stub_strat"
    warmup_bars = 5

    def __init__(self, *, entry_sym: str | None = None, exit_sym: str | None = None) -> None:
        self._entry_sym = entry_sym
        self._exit_sym = exit_sym

    def prepare(self, candles):
        return None

    def evaluate_open(self, *, symbol, candles, bar_index, prepared, current_stop_price, tick_size):
        if symbol == self._exit_sym:
            return ExitSignal(symbol, candles[bar_index].close, "TREND_EXIT", candles[bar_index].close)
        return None

    def evaluate_entry(self, *, symbol, candles, bar_index, prepared, has_open_position, cooldown_remaining_bars):
        if symbol == self._entry_sym and not has_open_position and cooldown_remaining_bars == 0:
            return EntryCandidate(
                symbol=symbol,
                strategy_name=self.name,
                close=candles[bar_index].close,
                atr_value=Decimal("2"),
                breakout_score=Decimal("2.0"),
                initial_stop_price=candles[bar_index].close - Decimal("6"),
            )
        return None


def test_executor_entry_partial_dust_and_smart_order_fail_emergency_exit(monkeypatch) -> None:
    cfg = load_config()
    now = datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc)
    start_dt = now - timedelta(hours=4 * 12)
    candles = {s: _make_candles(12, start_dt=start_dt) for s in cfg.exchange.watchlist}

    # Case 1: PARTIAL_FILL_DUST does not open tracked position.
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDT": Balance("USDT", Decimal("400.00"), Decimal("0"))}, candles=candles)
    ex.fill_qty_override = Decimal("0.005")  # 0.005 * 100 = 0.50 < minAmount 1.0

    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(entry_sym="BTC_USDT"))
    res_dust = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate("APPROVE"),  # type: ignore[arg-type]
        now_fn=lambda: now,
        sleeper=lambda _: None,
    )
    assert any(a["action"] == "PARTIAL_FILL_DUST" for a in res_dust.actions)
    assert store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDT"].status == "FLAT"

    # Case 2: Smart Order creation fails -> immediate MARKET exit + HALTED_SOFT.
    ex.fill_qty_override = None
    ex.fail_create_stop = True
    res_fail = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate("APPROVE"),  # type: ignore[arg-type]
        now_fn=lambda: now,
        sleeper=lambda _: None,
    )
    assert any(a["action"] == "SMART_ORDER_FAILED_FLATTEN" for a in res_fail.actions)
    assert len(ex.market_sells) == 1
    assert store.load_cycle_snapshot(cfg.exchange.watchlist).runtime.halted is True


def test_executor_daily_heartbeat_vs_quiet_cycle(monkeypatch) -> None:
    cfg = load_config()
    # Poloniex 00:00 UTC boundary candle closes at 23:59:59.999Z -> heartbeat notification enabled.
    hb_now = datetime(2026, 12, 7, 0, 1, tzinfo=timezone.utc)
    start_hb = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
    candles_hb = {s: _make_candles(12, start_dt=start_hb) for s in cfg.exchange.watchlist}

    db = FakeFirestoreClient(clock_fn=lambda: hb_now)
    store = FirestoreStore(db, now_fn=lambda: hb_now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDT": Balance("USDT", Decimal("400.00"), Decimal("0"))}, candles=candles_hb)
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy())

    sent_msgs: list[str] = []
    res_hb = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate(),  # type: ignore[arg-type]
        notifier=sent_msgs.append,
        now_fn=lambda: hb_now,
        sleeper=lambda _: None,
    )
    assert res_hb.is_heartbeat is True
    assert res_hb.should_notify is True
    assert len(sent_msgs) == 1

    # 04:00 UTC quiet cycle -> should_notify is False.
    quiet_now = datetime(2026, 12, 7, 4, 1, tzinfo=timezone.utc)
    start_q = quiet_now - timedelta(hours=4 * 12)
    candles_q = {s: _make_candles(12, start_dt=start_q) for s in cfg.exchange.watchlist}
    ex.candles = candles_q
    sent_msgs.clear()
    res_q = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate(),  # type: ignore[arg-type]
        notifier=sent_msgs.append,
        now_fn=lambda: quiet_now,
        sleeper=lambda _: None,
    )
    assert res_q.is_heartbeat is False
    assert res_q.should_notify is False
    assert sent_msgs == []


def test_reconciler_requires_market_rules_without_fallback() -> None:
    cfg = load_config()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    candles = {s: _make_candles(10) for s in cfg.exchange.watchlist}
    ex = _MockExchange(balances={"USDT": Balance("USDT", Decimal("400"), Decimal("0"))}, candles=candles)
    incomplete_rules = ex.get_market_rules(["BTC_USDT"])

    with pytest.raises(ValueError, match="Missing MarketRules"):
        reconcile_state(
            config=cfg,
            adapter=ex,
            store=store,
            snapshot=snap,
            candles_by_symbol=candles,
            market_rules=incomplete_rules,
            now_fn=lambda: now,
        )


def test_executor_unfilled_exit_keeps_position_open_and_halts(monkeypatch) -> None:
    cfg = load_config()
    now = datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc)
    start_dt = now - timedelta(hours=4 * 12)
    candles = {s: _make_candles(12, start_dt=start_dt) for s in cfg.exchange.watchlist}

    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDT": Balance("USDT", Decimal("400.00"), Decimal("0"))}, candles=candles)

    # First open BTC_USDT cleanly.
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(entry_sym="BTC_USDT"))
    res_open = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate("APPROVE"),  # type: ignore[arg-type]
        now_fn=lambda: now,
        sleeper=lambda _: None,
    )
    assert any(a["action"] == "ENTRY_OPENED" for a in res_open.actions)
    opened_pos = store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDT"]
    assert opened_pos.status == "OPEN"
    ex.balances["BTC"] = Balance("BTC", opened_pos.qty, Decimal("0"))
    ex.balances["USDT"] = Balance(
        "USDT",
        Decimal("400.00") - (opened_pos.qty * opened_pos.entry_price),
        Decimal("0"),
    )

    # Next cycle triggers EXIT, but both IOC and MARKET sell return 0 filled_qty -> must NOT mark FLAT!
    ex.sell_fill_qty_override = Decimal("0")
    later = now + timedelta(hours=4)
    ex.candles = {s: _make_candles(12, start_dt=later - timedelta(hours=4 * 12)) for s in cfg.exchange.watchlist}
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(exit_sym="BTC_USDT"))
    res_exit = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate("APPROVE"),  # type: ignore[arg-type]
        now_fn=lambda: later,
        sleeper=lambda _: None,
    )
    assert any(a["action"] == "EXIT_ORDER_UNFILLED" for a in res_exit.actions)
    after_snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    assert after_snap.positions["BTC_USDT"].status == "OPEN"
    assert after_snap.runtime.halted is True
    assert after_snap.runtime.halt_reason == "EXIT_ORDER_UNFILLED:BTC_USDT"
