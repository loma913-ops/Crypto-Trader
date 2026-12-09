"""Unit tests for conservative PaperAdapter execution and virtual stop simulation."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Sequence
import pytest

from adapters.base import Candle, CurrencyHealth, MarketRules, OrderBookTop
from adapters.paper import PaperAdapter
from config import PaperConfig
from ops.store import FirestoreStore
from tests.fakes import FakeFirestoreClient


class _StubPublicAdapter:
    _allow_private_writes = False

    def __init__(self, book: OrderBookTop) -> None:
        self._book = book
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        return {
            "BTC_USDC": MarketRules("BTC_USDC", "BTC", "USDC", 2, 6, Decimal("1"), Decimal("0.00001"), "NORMAL")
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
        return []

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        return self._book


def _setup_paper(now: datetime) -> tuple[PaperAdapter, FirestoreStore]:
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=("BTC_USDC",),
        quote_currency="USDC",
        initial_capital_usdc=Decimal("400.00"),
    )
    paper_cfg = PaperConfig(
        initial_capital_usdc=Decimal("400.00"),
        taker_fee_pct=Decimal("0.002"),
        slippage_pct=Decimal("0.002"),
    )
    book = OrderBookTop("BTC_USDC", Decimal("99900"), Decimal("1"), Decimal("100000"), Decimal("1"), 1700000000000)
    adapter = PaperAdapter(_StubPublicAdapter(book), store, paper_cfg, "USDC", now_fn=lambda: now)
    return adapter, store


def test_paper_ioc_buy_slippage_and_fee_and_unfilled_cap() -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    adapter, _ = _setup_paper(now)

    # Limit below best_ask -> IOC cancels with 0 fill.
    canceled = adapter.place_ioc_limit_order("BTC_USDC", "BUY", Decimal("0.001"), Decimal("99999"), "c1")
    assert canceled.filled_qty == Decimal("0")
    assert canceled.status == "CANCELED"

    # Marketable limit clears best_ask -> fills at min(limit, best_ask * 1.002) = 100200.
    fill = adapter.place_ioc_limit_order("BTC_USDC", "BUY", Decimal("0.001"), Decimal("100400"), "c2")
    assert fill.filled_qty == Decimal("0.001")
    assert fill.avg_price == Decimal("100200.000")
    assert fill.fee == Decimal("0.200400000")

    bals = adapter.get_balances()
    assert bals["BTC"].total == Decimal("0.001")
    assert bals["USDC"].total == Decimal("400.00") - Decimal("100.200") - Decimal("0.200400000")


def test_paper_virtual_stop_intrabar_trigger_and_gap_fill() -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    adapter, _ = _setup_paper(now)

    adapter.place_ioc_limit_order("BTC_USDC", "BUY", Decimal("0.001"), Decimal("100400"), "c2")
    stop = adapter.create_stop_order("BTC_USDC", "SELL", Decimal("0.001"), Decimal("95000"), "stp_1")
    assert len(adapter.list_open_stop_orders()) == 1

    # Closed candle AFTER stop creation whose low pierces 95000 while open > 95000.
    t0_ms = int((now + timedelta(minutes=1)).timestamp() * 1000)
    t1_ms = int((now + timedelta(hours=4)).timestamp() * 1000)
    candle_hit = Candle(
        open_time_ms=t0_ms,
        close_time_ms=t1_ms,
        open=Decimal("99000"),
        high=Decimal("99500"),
        low=Decimal("94000"),
        close=Decimal("96000"),
        volume=Decimal("10"),
        quote_volume=Decimal("960000"),
    )
    triggered = adapter.evaluate_virtual_stops({"BTC_USDC": [candle_hit]})
    assert len(triggered) == 1
    assert triggered[0].smart_order_id == stop.smart_order_id
    assert triggered[0].state == "TRIGGERED"
    assert triggered[0].fill_price == Decimal("95000") * Decimal("0.998")
    assert adapter.list_open_stop_orders() == []

    bals = adapter.get_balances()
    assert bals["BTC"].total == Decimal("0")
    assert adapter.get_wallet_activity(0, t1_ms) == []


def test_paper_close_and_invalid_side_validation() -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    db = FakeFirestoreClient(clock_fn=lambda: now)
    store = FirestoreStore(db, now_fn=lambda: now)
    store.bootstrap_initial_state(
        symbols=("BTC_USDC",),
        quote_currency="USDC",
        initial_capital_usdc=Decimal("400.00"),
    )
    paper_cfg = PaperConfig(
        initial_capital_usdc=Decimal("400.00"),
        taker_fee_pct=Decimal("0.002"),
        slippage_pct=Decimal("0.002"),
    )
    book = OrderBookTop("BTC_USDC", Decimal("99900"), Decimal("1"), Decimal("100000"), Decimal("1"), 1700000000000)
    pub = _StubPublicAdapter(book)
    with PaperAdapter(pub, store, paper_cfg, "USDC", now_fn=lambda: now) as adapter:
        with pytest.raises(ValueError, match="Unsupported order side"):
            adapter.place_ioc_limit_order("BTC_USDC", "HOLD", Decimal("0.001"), Decimal("100000"), "bad1")
        with pytest.raises(ValueError, match="Unsupported order side"):
            adapter.create_stop_order("BTC_USDC", "HOLD", Decimal("0.001"), Decimal("95000"), "bad2")
    assert pub.closed is True


def test_paper_market_order_buy_quote_amount_and_sell_base_qty() -> None:
    now = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    adapter, _ = _setup_paper(now)

    # BUY MARKET interprets quantity as quote USDC/USDC amount (Kraken Pro viqc parity).
    buy_fill = adapter.place_market_order("BTC_USDC", "BUY", Decimal("100.20"), "mkt_buy")
    expected_qty = Decimal("100.20") / (Decimal("100000") * Decimal("1.002"))
    assert buy_fill.status == "FILLED"
    assert buy_fill.filled_qty == expected_qty
    assert buy_fill.avg_price == Decimal("100200.000")

    sell_fill = adapter.place_market_order("BTC_USDC", "SELL", expected_qty, "mkt_sell")
    assert sell_fill.status == "FILLED"
    assert sell_fill.filled_qty == expected_qty
    assert adapter.get_balances()["BTC"].total == Decimal("0")
