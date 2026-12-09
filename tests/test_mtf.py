"""Unit and integration tests for composable Multi-Timeframe (4H regime + 1H entry) execution."""

from __future__ import annotations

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
)
from backtest.run_backtest import run_simulation
from config import load_config
from core.executor import run_trading_cycle
from core.reconciler import reconcile_state
from core.strategies.base import EntryCandidate, ExitSignal, RatchetSignal
from core.strategies.mtf import (
    build_regime_index_map,
    evaluate_mtf_entry,
    evaluate_mtf_open,
    is_leader_regime_allowed,
    is_regime_bar_close,
    latest_closed_regime_index,
)
from core.strategies.registry import build_strategy
from llm.news_fetcher import NewsFetchResult
from llm.veto_gate import VetoOutcome
from ops.store import FirestoreStore, PositionEventDoc
from tests.fakes import FakeFirestoreClient


def _make_series(
    *,
    count: int,
    step_hours: int,
    start_dt: datetime,
    closes: Sequence[Decimal] | None = None,
    spread: Decimal = Decimal("2"),
    base_price: Decimal = Decimal("100"),
) -> list[Candle]:
    out: list[Candle] = []
    for idx in range(count):
        open_dt = start_dt + timedelta(hours=step_hours * idx)
        close_dt = open_dt + timedelta(hours=step_hours) - timedelta(milliseconds=1)
        close_val = closes[idx] if closes is not None else base_price
        out.append(
            Candle(
                open_time_ms=int(open_dt.timestamp() * 1000),
                close_time_ms=int(close_dt.timestamp() * 1000),
                open=close_val,
                high=close_val + spread,
                low=close_val - spread,
                close=close_val,
                volume=Decimal("100"),
                quote_volume=Decimal("10000"),
            )
        )
    return out


class _ControlledMtfStrategy:
    """Deterministic strategy stub with configurable regime, entry, exit, and ATR."""

    def __init__(
        self,
        *,
        common_cfg: Any,
        warmup_bars: int = 2,
        regime_bullish_bars: set[int] | None = None,
        entry_bars: set[int] | None = None,
        exit_bars: set[int] | None = None,
        ratchet_bars: dict[int, Decimal] | None = None,
        entry_atr: Decimal = Decimal("1"),
        regime_atr: Decimal = Decimal("5"),
    ) -> None:
        self._common = common_cfg
        self._warmup = warmup_bars
        self._regime_bullish_bars = regime_bullish_bars if regime_bullish_bars is not None else set()
        self._entry_bars = entry_bars if entry_bars is not None else set()
        self._exit_bars = exit_bars if exit_bars is not None else set()
        self._ratchet_bars = ratchet_bars if ratchet_bars is not None else {}
        self._entry_atr = entry_atr
        self._regime_atr = regime_atr

    @property
    def name(self) -> str:
        return "controlled_mtf"

    @property
    def warmup_bars(self) -> int:
        return self._warmup

    @property
    def common_config(self) -> Any:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> dict[str, Any]:
        # Distinguish 1H (3600s) vs 4H (14400s) series cleanly via bar duration.
        if len(candles) >= 2 and (candles[1].open_time_ms - candles[0].open_time_ms) >= 14_400_000:
            return {"atr": self._regime_atr}
        return {"atr": self._entry_atr}

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
    ) -> bool:
        return bar_index in self._regime_bullish_bars

    def stop_atr_at(self, prepared: Any, bar_index: int) -> Decimal | None:
        return prepared["atr"]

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
        if has_open_position or cooldown_remaining_bars > 0 or bar_index not in self._entry_bars:
            return None
        close = candles[bar_index].close
        atr_val = prepared["atr"]
        return EntryCandidate(
            symbol=symbol,
            strategy_name=self.name,
            close=close,
            atr_value=atr_val,
            breakout_score=Decimal("2.0"),
            initial_stop_price=close - (self._common.atr_stop_multiplier * atr_val),
        )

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
    ) -> ExitSignal | RatchetSignal | None:
        close = candles[bar_index].close
        if bar_index in self._exit_bars:
            return ExitSignal(
                symbol=symbol,
                close=close,
                reason="REGIME_TREND_EXIT",
                reference_price=close,
            )
        if bar_index in self._ratchet_bars:
            new_stop = self._ratchet_bars[bar_index]
            if new_stop > current_stop_price:
                return RatchetSignal(
                    symbol=symbol,
                    current_stop_price=current_stop_price,
                    new_stop_price=new_stop,
                )
        return None


def test_mtf_index_mapping_is_strictly_causal() -> None:
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    # 3 closed 4H bars: [00-04), [04-08), [08-12)
    h4 = _make_series(count=3, step_hours=4, start_dt=start)
    # 12 closed 1H bars: [00-01) .. [11-12)
    h1 = _make_series(count=12, step_hours=1, start_dt=start)

    idx_map = build_regime_index_map(h1, h4)
    # Bars 0,1,2 (closing at 01:00, 02:00, 03:00) have NO closed 4H bar yet -> None!
    assert idx_map[:3] == [None, None, None]
    # Bars 3,4,5,6 (closing at 04:00, 05:00, 06:00, 07:00) see only 4H bar 0 (closed 04:00)
    assert idx_map[3:7] == [0, 0, 0, 0]
    # Bars 7,8,9,10 (closing at 08:00..11:00) see 4H bar 1 (closed 08:00)
    assert idx_map[7:11] == [1, 1, 1, 1]
    # Bar 11 (closing at 12:00) sees 4H bar 2 (closed 12:00)
    assert idx_map[11] == 2

    # Check latest_closed_regime_index and is_regime_bar_close boundaries
    assert latest_closed_regime_index(h1[2], h4) is None
    assert latest_closed_regime_index(h1[3], h4) == 0
    assert latest_closed_regime_index(h1[6], h4) == 0
    assert latest_closed_regime_index(h1[7], h4) == 1

    assert is_regime_bar_close(h1[3], h4[0]) is True
    assert is_regime_bar_close(h1[4], h4[0]) is False
    assert is_regime_bar_close(h1[7], h4[1]) is True


def test_all_five_strategies_implement_is_regime_bullish_and_stop_atr() -> None:
    cfg = load_config()
    start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    # Steady uptrend series long enough for warmup of all 5 strategies (max=200)
    uptrend_closes = [Decimal("100") + Decimal(i) * Decimal("0.5") for i in range(250)]
    uptrend = _make_series(count=250, step_hours=4, start_dt=start, closes=uptrend_closes, spread=Decimal("1.5"))

    # Downtrend series: rise first 125 bars then fall sharply below all EMAs/clouds
    downtrend_closes = [
        Decimal("200") + Decimal(i) * Decimal("0.2") if i < 125 else Decimal("225") - Decimal(i - 125) * Decimal("1.5")
        for i in range(250)
    ]
    downtrend = _make_series(count=250, step_hours=4, start_dt=start, closes=downtrend_closes, spread=Decimal("1.5"))

    for strat_name in ("donchian_ema", "ichimoku", "keltner_breakout", "supertrend_rsi", "dual_ema_adx", "custom", "parabolic_sar"):
        strat = build_strategy(cfg.strategy, strat_name)
        up_prep = strat.prepare(uptrend)
        down_prep = strat.prepare(downtrend)
        last_idx = len(uptrend) - 1

        assert strat.is_regime_bullish(candles=uptrend, bar_index=last_idx, prepared=up_prep) is True
        assert strat.is_regime_bullish(candles=downtrend, bar_index=last_idx, prepared=down_prep) is False
        atr_val = strat.stop_atr_at(up_prep, last_idx)
        assert atr_val is not None and atr_val > Decimal("0")


def test_mtf_entry_gating_4h_atr_stop_and_4h_boundary_open_eval() -> None:
    cfg = load_config()
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    h4 = _make_series(count=4, step_hours=4, start_dt=start, base_price=Decimal("100"))
    h1 = _make_series(count=16, step_hours=1, start_dt=start, base_price=Decimal("100"))

    # 4H bar 1 is bullish, 4H bar 2 is bearish; 1H bars 7..15 all trigger entry
    strat = _ControlledMtfStrategy(
        common_cfg=cfg.strategy.common,
        regime_bullish_bars={1},
        entry_bars=set(range(7, 16)),
        exit_bars={1, 2},
        ratchet_bars={1: Decimal("90")},
        entry_atr=Decimal("1"),
        regime_atr=Decimal("5"),
    )
    h1_prep = strat.prepare(h1)
    h4_prep = strat.prepare(h4)
    idx_map = build_regime_index_map(h1, h4)

    # At 1H bar 8 (within bullish 4H bar 1): entry allowed, stop uses 4H ATR (5 * 3.0 = 15 -> stop=85)
    cand = evaluate_mtf_entry(
        strategy=strat,
        symbol="BTC_USDT",
        entry_candles=h1,
        entry_bar_index=8,
        entry_prepared=h1_prep,
        regime_candles=h4,
        regime_bar_index=idx_map[8],
        regime_prepared=h4_prep,
        regime_interval="HOUR_4",
        allow_regime_bar_entry=True,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand is not None
    assert cand.atr_value == Decimal("5")
    assert cand.initial_stop_price == Decimal("85")
    assert cand.metadata["mtf_entry_source"] == "entry_tf"
    assert cand.metadata["mtf_regime_interval"] == "HOUR_4"
    assert cand.metadata["mtf_regime_atr"] == "5"

    # At 1H bar 7 (exact close of bullish 4H bar 1): if 1H has no fresh entry (not in entry_bars),
    # allow_regime_bar_entry=True still captures the fresh 4H entry on bar 1!
    strat_regime_only = _ControlledMtfStrategy(
        common_cfg=cfg.strategy.common,
        regime_bullish_bars={1},
        entry_bars={1},  # fires on 4H bar 1, NOT on 1H bar 7
        entry_atr=Decimal("1"),
        regime_atr=Decimal("5"),
    )
    cand_regime = evaluate_mtf_entry(
        strategy=strat_regime_only,
        symbol="BTC_USDT",
        entry_candles=h1,
        entry_bar_index=7,
        entry_prepared=strat_regime_only.prepare(h1),
        regime_candles=h4,
        regime_bar_index=idx_map[7],
        regime_prepared=strat_regime_only.prepare(h4),
        regime_interval="HOUR_4",
        allow_regime_bar_entry=True,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand_regime is not None
    assert cand_regime.metadata["mtf_entry_source"] == "regime_close"
    assert cand_regime.atr_value == Decimal("5")
    assert cand_regime.initial_stop_price == Decimal("85")

    # With allow_regime_bar_entry=False, the same bar returns None
    cand_regime_off = evaluate_mtf_entry(
        strategy=strat_regime_only,
        symbol="BTC_USDT",
        entry_candles=h1,
        entry_bar_index=7,
        entry_prepared=strat_regime_only.prepare(h1),
        regime_candles=h4,
        regime_bar_index=idx_map[7],
        regime_prepared=strat_regime_only.prepare(h4),
        regime_interval="HOUR_4",
        allow_regime_bar_entry=False,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert cand_regime_off is None

    # At 1H bar 12 (within bearish 4H bar 2): entry blocked by 4H regime!
    blocked = evaluate_mtf_entry(
        strategy=strat,
        symbol="BTC_USDT",
        entry_candles=h1,
        entry_bar_index=12,
        entry_prepared=h1_prep,
        regime_candles=h4,
        regime_bar_index=idx_map[12],
        regime_prepared=h4_prep,
        regime_interval="HOUR_4",
        allow_regime_bar_entry=True,
        has_open_position=False,
        cooldown_remaining_bars=0,
    )
    assert blocked is None

    # Open evaluation on intermediate 1H bar 8 (not 4H close) must return None
    mid_open = evaluate_mtf_open(
        strategy=strat,
        symbol="BTC_USDT",
        entry_candle=h1[8],
        regime_candles=h4,
        regime_bar_index=idx_map[8],
        regime_prepared=h4_prep,
        current_stop_price=Decimal("85"),
        tick_size=Decimal("0.01"),
    )
    assert mid_open is None

    # Open evaluation on 4H close bar 11 (4H bar 2 close) fires ExitSignal
    close_open = evaluate_mtf_open(
        strategy=strat,
        symbol="BTC_USDT",
        entry_candle=h1[11],
        regime_candles=h4,
        regime_bar_index=idx_map[11],
        regime_prepared=h4_prep,
        current_stop_price=Decimal("85"),
        tick_size=Decimal("0.01"),
    )
    assert isinstance(close_open, ExitSignal)
    assert close_open.reason == "REGIME_TREND_EXIT"


def test_run_simulation_mtf_requires_regime_candles_and_enforces_4h_cooldown() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        strategy=replace(
            cfg.strategy,
            common=replace(cfg.strategy.common, reentry_cooldown_bars=2, atr_stop_multiplier=Decimal("3.0")),
        ),
        backtest=replace(cfg.backtest, taker_fee_pct=Decimal("0.001"), slippage_pct=Decimal("0.0")),
    )
    rules = {
        "BTC_USDT": MarketRules("BTC_USDT", "BTC", "USDT", 2, 6, Decimal("1"), Decimal("0.0001"), "NORMAL")
    }
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    # 8 4H bars (32 hours), 32 1H bars
    h4 = _make_series(count=8, step_hours=4, start_dt=start, base_price=Decimal("100"), spread=Decimal("1"))
    h1 = _make_series(count=32, step_hours=1, start_dt=start, base_price=Decimal("100"), spread=Decimal("1"))
    # Force an intrabar stop hit on 1H bar 13 (inside 4H bar 3): stop will be 100 - 3*5 = 85
    h1[13] = replace(h1[13], low=Decimal("80"))

    # Missing regime_candles_by_symbol must fail fast
    strat_err = _ControlledMtfStrategy(common_cfg=cfg.strategy.common)
    with pytest.raises(ValueError, match="regime_candles_by_symbol"):
        run_simulation(
            config=cfg,
            strategy=strat_err,
            candles_by_symbol={"BTC_USDT": h1},
            market_rules=rules,
            initial_capital_usdt=Decimal("400"),
        )

    # Entry fires at 1H bar 11 (4H bar 2 close), fills at 1H bar 12 open, stops out at 1H bar 13.
    # Cooldown is 2 * 4H bars = 8 1H bars (13 + 8 = 21). Re-entry allowed only at bar >= 21!
    strat = _ControlledMtfStrategy(
        common_cfg=cfg.strategy.common,
        warmup_bars=2,
        regime_bullish_bars={2, 3, 4, 5, 6, 7},
        entry_bars={11, 14, 21},  # bar 14 MUST be blocked by 4H cooldown; bar 21 allowed!
        exit_bars={7},
        entry_atr=Decimal("1"),
        regime_atr=Decimal("5"),
    )
    summary = run_simulation(
        config=cfg,
        strategy=strat,
        candles_by_symbol={"BTC_USDT": h1},
        regime_candles_by_symbol={"BTC_USDT": h4},
        market_rules=rules,
        initial_capital_usdt=Decimal("400"),
    )
    # Trade 1: stop-out at bar 13; Trade 2: re-entry after bar 21, liquidated at end
    assert summary.trade_count == 1
    assert summary.open_positions_at_end == 1


class _MtfMockExchange:
    def __init__(
        self,
        *,
        balances: dict[str, Balance],
        h1_candles: dict[str, list[Candle]],
        h4_candles: dict[str, list[Candle]],
    ) -> None:
        self.balances = balances
        self.h1_candles = h1_candles
        self.h4_candles = h4_candles
        self.fetched_intervals: list[str] = []
        self.stops: dict[str, StopOrder] = {}
        self.book_price = Decimal("100")

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        return {
            s: MarketRules(s, s.split("_")[0], "USDT", 2, 6, Decimal("1"), Decimal("0.0001"), "NORMAL")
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
        self.fetched_intervals.append(interval)
        source = self.h4_candles if interval == "HOUR_4" else self.h1_candles
        rows = source[symbol]
        if end_time_ms is not None:
            rows = [c for c in rows if c.close_time_ms <= end_time_ms]
        return rows[-limit:]

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        return OrderBookTop(symbol, self.book_price - Decimal("0.1"), Decimal("10"), self.book_price, Decimal("10"), 1700000000000)

    def get_balances(self) -> dict[str, Balance]:
        return dict(self.balances)

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[Any]:
        return []

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        return OrderFill("ord_1", client_order_id, symbol, side, quantity, self.book_price, Decimal("0.1"), "USDT", "FILLED")

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        return OrderFill("ord_m", client_order_id, symbol, side, quantity, self.book_price, Decimal("0.1"), "USDT", "FILLED")

    def create_stop_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        stp = StopOrder("stp_1", client_order_id, symbol, side, quantity, stop_price, "PENDING")
        self.stops["stp_1"] = stp
        return stp

    def replace_stop_order(
        self,
        smart_order_id: str,
        new_stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        old = self.stops[smart_order_id]
        stp = StopOrder("stp_2", client_order_id, old.symbol, old.side, old.quantity, new_stop_price, "PENDING")
        self.stops.pop(smart_order_id, None)
        self.stops["stp_2"] = stp
        return stp

    def cancel_stop_order(self, smart_order_id: str) -> None:
        self.stops.pop(smart_order_id, None)

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        pass

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        self.stops.clear()

    def list_open_stop_orders(self) -> list[StopOrder]:
        return [s for s in self.stops.values() if s.state == "PENDING"]

    def get_stop_order(self, smart_order_id: str) -> StopOrder | None:
        return self.stops.get(smart_order_id)


class _StubNews:
    def fetch_for_asset(self, base_asset: str) -> NewsFetchResult:
        return NewsFetchResult((), ("CoinDesk",), {}, all_feeds_failed=False)


class _StubVeto:
    def evaluate(self, **kwargs: Any) -> VetoOutcome:
        return VetoOutcome(
            decision="APPROVE",
            confidence=0.9,
            risk_flags=(),
            rationale="Approved.",
            prompt_hash="hash",
            feed_status="ok=1,failed=0",
            setup_json="{}",
            headlines=(),
            tokens_in=50,
            tokens_out=10,
            latency_ms=10,
            model_id="gemini-3.8-flash",
        )


def test_live_executor_and_reconciler_mtf_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        strategy=replace(
            cfg.strategy,
            common=replace(cfg.strategy.common, reentry_cooldown_bars=3, atr_stop_multiplier=Decimal("3.0")),
        ),
    )

    # Start at 00:00 UTC; run first cycle at 05:01 UTC (latest closed 1H bar is 04:00..05:00, not a 4H close;
    # latest closed 4H bar is 00:00..04:00, index 5 if 6 bars from prev day)
    start_dt = datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)
    now_mid = datetime(2026, 12, 7, 5, 1, tzinfo=timezone.utc)
    h4 = {s: _make_series(count=8, step_hours=4, start_dt=start_dt, base_price=Decimal("100")) for s in cfg.exchange.watchlist}
    h1 = {s: _make_series(count=32, step_hours=1, start_dt=start_dt, base_price=Decimal("100")) for s in cfg.exchange.watchlist}

    db = FakeFirestoreClient(clock_fn=lambda: now_mid)
    store = FirestoreStore(db, now_fn=lambda: now_mid)
    store.bootstrap_initial_state(
        symbols=cfg.exchange.watchlist,
        quote_currency="USDT",
        initial_capital_usdt=Decimal("400.00"),
    )
    ex = _MtfMockExchange(
        balances={"USDT": Balance("USDT", Decimal("400.00"), Decimal("0"))},
        h1_candles=h1,
        h4_candles=h4,
    )

    # Executor slices last warmup+2=4 bars for both 1H and 4H series -> latest closed bar is index 3
    strat = _ControlledMtfStrategy(
        common_cfg=cfg.strategy.common,
        warmup_bars=2,
        regime_bullish_bars={2, 3},
        entry_bars={1, 2, 3},
        exit_bars={3},
        entry_atr=Decimal("1"),
        regime_atr=Decimal("5"),
    )
    monkeypatch.setattr("core.executor.build_strategy", lambda *_: strat)

    res1 = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNews(),  # type: ignore[arg-type]
        veto_gate=_StubVeto(),  # type: ignore[arg-type]
        now_fn=lambda: now_mid,
        sleeper=lambda _: None,
    )
    assert "HOUR_1" in ex.fetched_intervals
    assert "HOUR_4" in ex.fetched_intervals
    assert any(a["action"] == "ENTRY_OPENED" for a in res1.actions)
    pos1 = store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDT"]
    assert pos1.status == "OPEN"
    # Stop anchored to 4H ATR (5 * 3.0 = 15 -> 85), NOT 1H ATR (1 * 3.0 = 3 -> 97)
    assert pos1.stop_price == Decimal("85.00")

    # Update mock exchange balances to hold opened BTC and run at 06:01 UTC (not a 4H close)
    ex.balances["BTC"] = Balance("BTC", pos1.qty, Decimal("0"))
    ex.balances["USDT"] = Balance("USDT", Decimal("400.00") - (pos1.qty * pos1.entry_price), Decimal("0"))
    now_0601 = datetime(2026, 12, 7, 6, 1, tzinfo=timezone.utc)
    res2 = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNews(),  # type: ignore[arg-type]
        veto_gate=_StubVeto(),  # type: ignore[arg-type]
        now_fn=lambda: now_0601,
        sleeper=lambda _: None,
    )
    # Even though 4H exit_bars contains 6, 06:00 is NOT a 4H close -> position stays OPEN
    assert store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDT"].status == "OPEN"
    assert not any(a["action"] == "EXIT_TREND" for a in res2.actions)

    # Run at 08:01 UTC (exact 4H bar close [04:00..08:00]): exit MUST trigger now!
    now_0801 = datetime(2026, 12, 7, 8, 1, tzinfo=timezone.utc)
    res3 = run_trading_cycle(
        config=cfg,
        adapter=ex,
        store=store,
        news_fetcher=_StubNews(),  # type: ignore[arg-type]
        veto_gate=_StubVeto(),  # type: ignore[arg-type]
        now_fn=lambda: now_0801,
        sleeper=lambda _: None,
    )
    assert any(a["action"] == "EXIT_TREND" for a in res3.actions)
    assert store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDT"].status == "FLAT"

    # Verify reconciler sets 4H-based cooldown (3 * 4H = 12 hours) when stop triggers off-cycle
    store.upsert_position_and_event(
        "BTC_USDT",
        store.load_cycle_snapshot(cfg.exchange.watchlist).positions["BTC_USDT"].revision,
        status="OPEN",
        strategy_name="controlled_mtf",
        qty=Decimal("1"),
        entry_price=Decimal("100"),
        entry_fee_usdt=Decimal("0.1"),
        entry_at=now_mid,
        smart_order_id="stp_off",
        stop_price=Decimal("85"),
        initial_stop_price=Decimal("85"),
        cooldown_until_candle_at=None,
        event=PositionEventDoc(
            event_id="evt_test_open",
            event_type="ENTRY_OPENED",
            strategy_name="controlled_mtf",
            exit_reason="",
            qty=Decimal("1"),
            price=Decimal("100"),
            fee_usdt=Decimal("0.1"),
            realized_pnl_usdt=Decimal("0"),
            smart_order_id="stp_off",
            client_order_id="cid_test_open",
        ),
    )
    ex.balances["BTC"] = Balance("BTC", Decimal("0"), Decimal("0"))
    ex.stops = {"stp_off": StopOrder("stp_off", "cid", "BTC_USDT", "SELL", Decimal("1"), Decimal("85"), "TRIGGERED", fill_price=Decimal("85"), fee_usdt=Decimal("0.1"))}
    snap_before_stop = store.load_cycle_snapshot(cfg.exchange.watchlist)
    recon = reconcile_state(
        config=cfg,
        adapter=ex,
        store=store,
        snapshot=snap_before_stop,
        candles_by_symbol={"BTC_USDT": h1["BTC_USDT"][:32]},
        market_rules=ex.get_market_rules(["BTC_USDT"]),
        now_fn=lambda: now_0801,
    )
    latest_h1_close = datetime.fromtimestamp(h1["BTC_USDT"][31].close_time_ms / 1000, tz=timezone.utc)
    assert recon.positions["BTC_USDT"].cooldown_until_candle_at == latest_h1_close + timedelta(hours=12)


def test_leader_regime_gate_allows_leader_blocks_alts_and_fails_closed() -> None:
    cfg = load_config()
    start = datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
    h4 = _make_series(count=4, step_hours=4, start_dt=start, base_price=Decimal("100"))

    bearish_leader = _ControlledMtfStrategy(
        common_cfg=cfg.strategy.common,
        regime_bullish_bars=set(),
        entry_bars=set(),
        exit_bars=set(),
        ratchet_bars={},
    )
    assert is_leader_regime_allowed(
        strategy=bearish_leader,
        symbol="BTC_USDT",
        leader_regime_enabled=True,
        leader_regime_symbol="BTC_USDT",
        leader_candles=h4,
        leader_bar_index=1,
        leader_prepared=None,
    ) is True
    assert is_leader_regime_allowed(
        strategy=bearish_leader,
        symbol="ETH_USDT",
        leader_regime_enabled=True,
        leader_regime_symbol="BTC_USDT",
        leader_candles=h4,
        leader_bar_index=1,
        leader_prepared=None,
    ) is False
    assert is_leader_regime_allowed(
        strategy=bearish_leader,
        symbol="ETH_USDT",
        leader_regime_enabled=False,
        leader_regime_symbol="BTC_USDT",
        leader_candles=h4,
        leader_bar_index=1,
        leader_prepared=None,
    ) is True

    bullish_leader = _ControlledMtfStrategy(
        common_cfg=cfg.strategy.common,
        regime_bullish_bars={1},
        entry_bars=set(),
        exit_bars=set(),
        ratchet_bars={},
    )
    assert is_leader_regime_allowed(
        strategy=bullish_leader,
        symbol="ETH_USDT",
        leader_regime_enabled=True,
        leader_regime_symbol="BTC_USDT",
        leader_candles=h4,
        leader_bar_index=1,
        leader_prepared={},
    ) is True
    # Missing leader data fails closed for altcoins
    assert is_leader_regime_allowed(
        strategy=bullish_leader,
        symbol="ETH_USDT",
        leader_regime_enabled=True,
        leader_regime_symbol="BTC_USDT",
        leader_candles=None,
        leader_bar_index=None,
        leader_prepared=None,
    ) is False
