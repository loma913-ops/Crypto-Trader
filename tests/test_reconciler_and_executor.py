"""Integration tests for reconciler, dust boundary, cashflow HWM, and cycle executor."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Sequence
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
from core.executor import execute_flatten, run_trading_cycle
from core.reconciler import reconcile_state
from core.strategies.base import EntryCandidate, ExitSignal
from llm.news_fetcher import NewsFetchResult
from llm.veto_gate import VetoOutcome
from ops.store import FirestoreStore, PositionEventDoc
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

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        return {
            s: MarketRules(s, s.split("_")[0], "USDC", 2, 6, Decimal("1"), Decimal("0.0001"), "NORMAL")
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
        return self.candles[symbol][-limit:]

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        return OrderBookTop(symbol, self.book_price - Decimal("0.1"), Decimal("10"), self.book_price, Decimal("10"), 1700000000000)

    def get_balances(self) -> dict[str, Balance]:
        return dict(self.balances)

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[WalletActivity]:
        return list(self.activities)

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        if side == "BUY" and self.fill_qty_override is not None:
            qty = self.fill_qty_override
        elif side == "SELL" and self.sell_fill_qty_override is not None:
            qty = self.sell_fill_qty_override
        else:
            qty = quantity
        assert len(client_order_id) <= 18
        return OrderFill("ord_1", client_order_id, symbol, side, qty, self.book_price, Decimal("0.1"), "USDC", "FILLED")

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        if side == "SELL":
            self.market_sells.append((symbol, quantity))
        qty = self.sell_fill_qty_override if (side == "SELL" and self.sell_fill_qty_override is not None) else quantity
        assert len(client_order_id) <= 18
        return OrderFill("ord_m", client_order_id, symbol, side, qty, self.book_price, Decimal("0.1"), "USDC", "FILLED")

    def create_stop_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        if self.fail_create_stop:
            raise RuntimeError("Kraken AddOrder stop-loss 500")
        assert len(client_order_id) <= 18
        stp = StopOrder("stp_new", client_order_id, symbol, side, quantity, stop_price, "PENDING")
        self.stops["stp_new"] = stp
        return stp

    def replace_stop_order(
        self,
        smart_order_id: str,
        new_stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        old = self.stops[smart_order_id]
        stp = StopOrder("stp_rat", client_order_id, old.symbol, old.side, old.quantity, new_stop_price, "PENDING")
        self.stops.pop(smart_order_id, None)
        self.stops["stp_rat"] = stp
        return stp

    def cancel_stop_order(self, smart_order_id: str) -> None:
        self.stops.pop(smart_order_id, None)

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        self.canceled_open_orders = True

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        self.stops.clear()

    def list_open_stop_orders(self) -> list[StopOrder]:
        return [s for s in self.stops.values() if s.state == "PENDING"]

    def get_stop_order(self, smart_order_id: str) -> StopOrder | None:
        return self.stops.get(smart_order_id)


class _StubNewsFetcher:
    def fetch_for_asset(self, base_asset: str) -> NewsFetchResult:
        return NewsFetchResult((), ("CoinDesk",), {}, all_feeds_failed=False)


class _StubVetoGate:
    def __init__(self, decision: str = "APPROVE") -> None:
        self._decision = decision

    def evaluate(self, **kwargs: Any) -> VetoOutcome:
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
        quote_currency="USDC",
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
            "USDC": Balance("USDC", Decimal("300.00"), Decimal("0")),
            "BTC": Balance("BTC", Decimal("0.005"), Decimal("0")),
        },
        candles=candles,
    )
    ex.activities = [
        WalletActivity("wd_1", "WITHDRAWAL", "USDC", Decimal("100.00"), "COMPLETED", int(now.timestamp() * 1000))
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
    assert recon2.mismatch_symbols == ("ETH_USDC",)
    assert recon2.halted_now is True
    assert recon2.runtime.halted is True
    assert ex.canceled_open_orders is True


class _StubStrategy:
    name = "stub_strat"
    warmup_bars = 5

    def __init__(self, *, entry_sym: str | None = None, exit_sym: str | None = None) -> None:
        self._entry_sym = entry_sym
        self._exit_sym = exit_sym

    def prepare(self, candles: Sequence[Candle]) -> None:
        return None

    def evaluate_open(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
        current_stop_price: Decimal,
        tick_size: Decimal,
        entry_price: Decimal | None = None,
        initial_stop_price: Decimal | None = None,
        peak_price: Decimal | None = None,
    ) -> ExitSignal | None:
        if symbol == self._exit_sym:
            return ExitSignal(symbol, candles[bar_index].close, "TREND_EXIT", candles[bar_index].close)
        return None

    def evaluate_entry(
        self,
        *,
        symbol: str,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
        has_open_position: bool,
        cooldown_remaining_bars: int,
    ) -> EntryCandidate | None:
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

    def is_regime_bullish(self, *, candles: Sequence[Candle], bar_index: int, prepared: Any) -> bool:
        return True

    def stop_atr_at(self, prepared: Any, bar_index: int) -> Decimal | None:
        return Decimal("2")


def test_executor_entry_partial_dust_and_smart_order_fail_emergency_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = load_config()
    cfg = replace(cfg, strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)))
    now = datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc)
    start_dt = now - timedelta(hours=4 * 12)
    candles = {s: _make_candles(12, start_dt=start_dt) for s in cfg.exchange.watchlist}

    # Case 1: PARTIAL_FILL_DUST does not open tracked position.
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDC": Balance("USDC", Decimal("400.00"), Decimal("0"))}, candles=candles)
    ex.fill_qty_override = Decimal("0.005")  # 0.005 * 100 = 0.50 < minAmount 1.0

    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(entry_sym="BTC_USDC"))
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
    assert store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDC"].status == "FLAT"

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


def test_executor_daily_heartbeat_vs_quiet_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config()
    cfg = replace(cfg, strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)))
    # Kraken 00:00 UTC boundary candle closes at 23:59:59.999Z -> heartbeat notification enabled.
    hb_now = datetime(2026, 12, 7, 0, 1, tzinfo=timezone.utc)
    start_hb = datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc)
    candles_hb = {s: _make_candles(12, start_dt=start_hb) for s in cfg.exchange.watchlist}

    db = FakeFirestoreClient(clock_fn=lambda: hb_now)
    store = FirestoreStore(db, now_fn=lambda: hb_now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDC": Balance("USDC", Decimal("400.00"), Decimal("0"))}, candles=candles_hb)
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
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    snap = store.load_cycle_snapshot(cfg.exchange.watchlist)
    candles = {s: _make_candles(10) for s in cfg.exchange.watchlist}
    ex = _MockExchange(balances={"USDC": Balance("USDC", Decimal("400"), Decimal("0"))}, candles=candles)
    incomplete_rules = ex.get_market_rules(["BTC_USDC"])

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


def test_executor_unfilled_exit_keeps_position_open_and_halts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = load_config()
    cfg = replace(cfg, strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)))
    now = datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc)
    start_dt = now - timedelta(hours=4 * 12)
    candles = {s: _make_candles(12, start_dt=start_dt) for s in cfg.exchange.watchlist}

    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDC": Balance("USDC", Decimal("400.00"), Decimal("0"))}, candles=candles)

    # First open BTC_USDC cleanly.
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(entry_sym="BTC_USDC"))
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
    opened_pos = store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDC"]
    assert opened_pos.status == "OPEN"
    ex.balances["BTC"] = Balance("BTC", opened_pos.qty, Decimal("0"))
    ex.balances["USDC"] = Balance(
        "USDC",
        Decimal("400.00") - (opened_pos.qty * opened_pos.entry_price),
        Decimal("0"),
    )

    # Next cycle triggers EXIT, but both IOC and MARKET sell return 0 filled_qty -> must NOT mark FLAT!
    ex.sell_fill_qty_override = Decimal("0")
    later = now + timedelta(hours=4)
    ex.candles = {s: _make_candles(12, start_dt=later - timedelta(hours=4 * 12)) for s in cfg.exchange.watchlist}
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(exit_sym="BTC_USDC"))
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
    assert after_snap.positions["BTC_USDC"].status == "OPEN"
    assert after_snap.runtime.halted is True
    assert after_snap.runtime.halt_reason == "EXIT_ORDER_UNFILLED:BTC_USDC"


def test_executor_partial_unfilled_exit_subhourly_heartbeat_and_error_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = load_config()
    cfg = replace(cfg, strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)))
    now = datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc)
    start_dt = now - timedelta(hours=4 * 12)
    candles = {s: _make_candles(12, start_dt=start_dt) for s in cfg.exchange.watchlist}

    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MockExchange(balances={"USDC": Balance("USDC", Decimal("400.00"), Decimal("0"))}, candles=candles)

    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(entry_sym="BTC_USDC"))
    run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate("APPROVE"),  # type: ignore[arg-type]
        now_fn=lambda: now,
        sleeper=lambda _: None,
    )
    opened_pos = store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDC"]
    ex.balances["BTC"] = Balance("BTC", opened_pos.qty, Decimal("0"))
    ex.balances["USDC"] = Balance("USDC", Decimal("400.00") - (opened_pos.qty * opened_pos.entry_price), Decimal("0"))

    # Seed consecutive_errors = 1; partial unfilled exit must keep position OPEN with remaining qty,
    # halt, and NOT reset consecutive_errors to 0 because errors_log is non-empty.
    pf = store.load_cycle_snapshot(cfg.exchange.watchlist).portfolio
    store.update_portfolio_state(pf.revision, consecutive_errors=1)

    ex.sell_fill_qty_override = opened_pos.qty / Decimal("4")  # IOC + MKT together fill 50%, leaving >= minAmount
    later = now + timedelta(hours=4)
    ex.candles = {s: _make_candles(12, start_dt=later - timedelta(hours=4 * 12)) for s in cfg.exchange.watchlist}
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy(exit_sym="BTC_USDC"))
    res_partial = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate("APPROVE"),  # type: ignore[arg-type]
        now_fn=lambda: later,
        sleeper=lambda _: None,
    )
    assert any(a["action"] == "EXIT_ORDER_PARTIAL_UNFILLED" for a in res_partial.actions)
    snap_after = store.load_cycle_snapshot(cfg.exchange.watchlist)
    assert snap_after.positions["BTC_USDC"].status == "OPEN"
    assert snap_after.positions["BTC_USDC"].qty > Decimal("0")
    assert snap_after.positions["BTC_USDC"].smart_order_id == ""
    assert snap_after.runtime.halted is True
    assert snap_after.runtime.halt_reason == "EXIT_ORDER_PARTIAL_UNFILLED:BTC_USDC"
    assert snap_after.portfolio.consecutive_errors == 1

    # Sub-hourly heartbeat check: 00:15 UTC close (00:15:00 boundary -> minute != 0) is NOT heartbeat,
    # while 00:00 UTC close (minute == 0) IS heartbeat.
    hb_min15 = datetime(2026, 12, 8, 0, 16, tzinfo=timezone.utc)
    db_hb = FakeFirestoreClient(clock_fn=lambda: hb_min15)
    store_hb = FirestoreStore(db_hb, now_fn=lambda: hb_min15)
    store_hb.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    sub_candles = []
    start_sub = datetime(2026, 12, 7, 21, 15, tzinfo=timezone.utc)
    for idx in range(12):
        o_dt = start_sub + timedelta(minutes=15 * idx)
        c_dt = o_dt + timedelta(minutes=15) - timedelta(milliseconds=1)
        sub_candles.append(
            Candle(
                open_time_ms=int(o_dt.timestamp() * 1000),
                close_time_ms=int(c_dt.timestamp() * 1000),
                open=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100"),
                volume=Decimal("10"),
                quote_volume=Decimal("1000"),
            )
        )
    ex_sub = _MockExchange(
        balances={"USDC": Balance("USDC", Decimal("400.00"), Decimal("0"))},
        candles={s: sub_candles for s in cfg.exchange.watchlist},
    )
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: _StubStrategy())
    res_sub = run_trading_cycle(
        config=cfg,
        adapter=ex_sub,
        store=store_hb,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=_StubVetoGate(),  # type: ignore[arg-type]
        now_fn=lambda: hb_min15,
        sleeper=lambda _: None,
    )
    assert res_sub.is_heartbeat is False


def test_execute_flatten_survives_single_symbol_orderbook_error() -> None:
    cfg = load_config()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    candles = {s: _make_candles(10) for s in cfg.exchange.watchlist}

    class _PartialBookFailExchange(_MockExchange):
        def get_orderbook_top(self, symbol: str) -> OrderBookTop:
            if symbol == "BTC_USDC":
                raise RuntimeError("orderbook timeout")
            return super().get_orderbook_top(symbol)

    ex = _PartialBookFailExchange(
        balances={
            "USDC": Balance("USDC", Decimal("200"), Decimal("0")),
            "BTC": Balance("BTC", Decimal("0.01"), Decimal("0")),
            "ETH": Balance("ETH", Decimal("1.0"), Decimal("0")),
        },
        candles=candles,
    )
    res = execute_flatten(config=cfg, adapter=ex, store=store)
    assert any("BTC_USDC: orderbook timeout" in e for e in res.errors)
    assert any(item.startswith("ETH_USDC:") for item in res.liquidated_symbols)
    assert store.load_runtime_config().halted is True


def test_executor_leader_gate_and_portfolio_risk_caps_skip_before_veto(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = load_config()
    cfg = replace(cfg, strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)))
    now = datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc)
    start_dt = now - timedelta(hours=4 * 12)
    candles = {s: _make_candles(12, start_dt=start_dt) for s in cfg.exchange.watchlist}

    class _CountingVetoGate(_StubVetoGate):
        def __init__(self) -> None:
            super().__init__("APPROVE")
            self.calls = 0

        def evaluate(self, **kwargs: Any) -> VetoOutcome:
            self.calls += 1
            return super().evaluate(**kwargs)

    class _LeaderAndMultiEntryStrategy(_StubStrategy):
        def __init__(self, *, leader_bullish: bool, entry_syms: set[str]) -> None:
            super().__init__()
            self._leader_bullish = leader_bullish
            self._entry_syms = entry_syms

        def is_regime_bullish(self, *, candles: Sequence[Candle], bar_index: int, prepared: Any) -> bool:
            return self._leader_bullish

        def evaluate_entry(
            self,
            *,
            symbol: str,
            candles: Sequence[Candle],
            bar_index: int,
            prepared: Any,
            has_open_position: bool,
            cooldown_remaining_bars: int,
        ) -> EntryCandidate | None:
            if symbol in self._entry_syms and not has_open_position and cooldown_remaining_bars == 0:
                return EntryCandidate(
                    symbol=symbol,
                    strategy_name=self.name,
                    close=candles[bar_index].close,
                    atr_value=Decimal("2"),
                    breakout_score=Decimal("2.0"),
                    initial_stop_price=candles[bar_index].close - Decimal("6"),
                )
            return None

    # 1. Bearish BTC_USDC blocks ETH_USDC before candidate or LLM veto evaluation
    db1 = FakeFirestoreClient(clock_fn=lambda: now)
    store1 = FirestoreStore(db1, now_fn=lambda: now)
    store1.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex1 = _MockExchange(
        balances={"USDC": Balance("USDC", Decimal("400.00"), Decimal("0"))},
        candles=candles,
    )
    veto1 = _CountingVetoGate()
    monkeypatch.setattr(
        "core.executor.build_strategy",
        lambda *_: _LeaderAndMultiEntryStrategy(leader_bullish=False, entry_syms={"ETH_USDC"}),
    )
    res1 = run_trading_cycle(
        config=cfg,
        adapter=ex1,
        store=store1,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=veto1,  # type: ignore[arg-type]
        now_fn=lambda: now,
        sleeper=lambda _: None,
    )
    assert veto1.calls == 0
    assert res1.actions == ()
    assert store1.load_cycle_snapshot(cfg.exchange.watchlist).positions["ETH_USDC"].status == "FLAT"

    # 2. Portfolio max_open_positions=3 blocks 4th candidate before LLM veto
    db2 = FakeFirestoreClient(clock_fn=lambda: now)
    store2 = FirestoreStore(db2, now_fn=lambda: now)
    store2.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDC",
        initial_capital_usdt=Decimal("400.00"),
    )
    snap2 = store2.load_cycle_snapshot(cfg.exchange.watchlist)
    for open_sym in ("BTC_USDC", "ETH_USDC", "SOL_USDC"):
        store2.upsert_position_and_event(
            open_sym,
            snap2.positions[open_sym].revision,
            status="OPEN",
            strategy_name="stub_strat",
            qty=Decimal("0.5"),
            entry_price=Decimal("100"),
            entry_fee_usdt=Decimal("0.1"),
            entry_at=now - timedelta(hours=4),
            smart_order_id=f"stp_{open_sym}",
            stop_price=Decimal("98"),
            initial_stop_price=Decimal("98"),
            cooldown_until_candle_at=None,
            event=PositionEventDoc(
                f"ev_{open_sym}",
                "ENTRY_OPENED",
                "stub_strat",
                "",
                Decimal("0.5"),
                Decimal("100"),
                Decimal("0.1"),
                Decimal("0"),
                f"stp_{open_sym}",
                f"cid_{open_sym}",
            ),
        )
    ex2 = _MockExchange(
        balances={
            "USDC": Balance("USDC", Decimal("250.00"), Decimal("0")),
            "BTC": Balance("BTC", Decimal("0.5"), Decimal("0")),
            "ETH": Balance("ETH", Decimal("0.5"), Decimal("0")),
            "SOL": Balance("SOL", Decimal("0.5"), Decimal("0")),
        },
        candles=candles,
    )
    ex2.stops = {
        f"stp_{s}": StopOrder(f"stp_{s}", f"cid_{s}", s, "SELL", Decimal("0.5"), Decimal("98"), "PENDING")
        for s in ("BTC_USDC", "ETH_USDC", "SOL_USDC")
    }
    veto2 = _CountingVetoGate()
    monkeypatch.setattr(
        "core.executor.build_strategy",
        lambda *_: _LeaderAndMultiEntryStrategy(leader_bullish=True, entry_syms={"LINK_USDC"}),
    )
    res2 = run_trading_cycle(
        config=cfg,
        adapter=ex2,
        store=store2,
        news_fetcher=_StubNewsFetcher(),  # type: ignore[arg-type]
        veto_gate=veto2,  # type: ignore[arg-type]
        now_fn=lambda: now,
        sleeper=lambda _: None,
    )
    assert veto2.calls == 0
    assert any(a["action"] == "MAX_OPEN_POSITIONS_REACHED" and a["symbol"] == "LINK_USDC" for a in res2.actions)
    assert store2.load_cycle_snapshot(cfg.exchange.watchlist).positions["LINK_USDC"].status == "FLAT"
