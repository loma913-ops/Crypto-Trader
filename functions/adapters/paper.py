"""Conservative Firestore-backed PaperAdapter for Stage 2 Shadow Mode."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Callable, Sequence
import uuid

from adapters.base import (
    Balance,
    Candle,
    CurrencyHealth,
    ExchangeAdapter,
    MarketRules,
    OrderBookTop,
    OrderFill,
    StopOrder,
    WalletActivity,
    split_symbol,
    validate_order_side,
)
from config import PaperConfig
from ops.clock import utc_now
from ops.store import FirestoreStore, PaperAccountDoc, PaperStopOrderRecord


def _to_stop_order(rec: PaperStopOrderRecord) -> StopOrder:
    return StopOrder(
        smart_order_id=rec.smart_order_id,
        client_order_id=rec.client_order_id,
        symbol=rec.symbol,
        side=rec.side,
        quantity=rec.quantity,
        stop_price=rec.stop_price,
        state=rec.state,
        fill_price=rec.fill_price,
        fee_usdc=rec.fee_usdc,
    )


class PaperAdapter(ExchangeAdapter):
    """Virtual execution adapter backed by Firestore paper_state/account and live public data."""

    def __init__(
        self,
        public_adapter: ExchangeAdapter,
        store: FirestoreStore,
        paper_cfg: PaperConfig,
        quote_currency: str,
        *,
        now_fn: Callable[[], datetime] = utc_now,
    ) -> None:
        if getattr(public_adapter, "allow_private_writes", False) or getattr(
            public_adapter, "_allow_private_writes", False
        ):
            raise ValueError("PaperAdapter requires a public-only adapter with private writes disabled.")
        self._public = public_adapter
        self._store = store
        self._paper_cfg = paper_cfg
        self._quote_currency = quote_currency.upper()
        self._now_fn = now_fn

    def close(self) -> None:
        """Close the underlying public exchange adapter if it exposes a close method."""
        close_fn = getattr(self._public, "close", None)
        if callable(close_fn):
            close_fn()

    def __enter__(self) -> PaperAdapter:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    # Delegated public read-only market data

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        return self._public.get_market_rules(symbols)

    def get_currency_health(self, assets: Sequence[str]) -> dict[str, CurrencyHealth]:
        return self._public.get_currency_health(assets)

    def get_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> list[Candle]:
        return self._public.get_candles(
            symbol,
            interval,
            limit,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
        )

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        return self._public.get_orderbook_top(symbol)

    # Virtual account & wallet isolation

    def get_balances(self) -> dict[str, Balance]:
        acct = self._store.load_paper_account()
        return {
            asset.upper(): Balance(asset=asset.upper(), available=qty, held=Decimal("0"))
            for asset, qty in acct.balances.items()
        }

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[WalletActivity]:
        # SHADOW mode is 100% virtual and isolated from real exchange cashflows.
        return []

    # Conservative intrabar stop evaluation (matches Stage 1 backtest/run_backtest.py)

    def evaluate_virtual_stops(
        self,
        candles_by_symbol: dict[str, list[Candle]],
    ) -> list[StopOrder]:
        """Check closed candles against PENDING virtual stops and settle any intrabar hits."""
        slip_rate = self._paper_cfg.slippage_pct
        fee_rate = self._paper_cfg.taker_fee_pct

        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], list[StopOrder]]:
            balances = dict(acct.balances)
            stops = dict(acct.stop_orders)
            triggered: list[StopOrder] = []

            for oid, rec in list(stops.items()):
                if rec.state != "PENDING":
                    continue
                candles = candles_by_symbol.get(rec.symbol) or []
                created_ms = int(rec.created_at.timestamp() * 1000)
                hit_fill_price: Decimal | None = None

                for candle in candles:
                    if candle.close_time_ms <= created_ms:
                        continue
                    if candle.open <= rec.stop_price:
                        hit_fill_price = candle.open * (Decimal("1") - slip_rate)
                        break
                    if candle.low <= rec.stop_price:
                        hit_fill_price = rec.stop_price * (Decimal("1") - slip_rate)
                        break

                if hit_fill_price is None:
                    continue

                base_asset, quote_asset = split_symbol(rec.symbol, self._quote_currency)
                avail_base = balances.get(base_asset, Decimal("0"))
                sell_qty = min(avail_base, rec.quantity)
                gross_proceeds = sell_qty * hit_fill_price
                fee_usdc = gross_proceeds * fee_rate
                net_proceeds = gross_proceeds - fee_usdc

                balances[base_asset] = max(Decimal("0"), avail_base - sell_qty)
                balances[quote_asset] = balances.get(quote_asset, Decimal("0")) + net_proceeds

                updated_rec = PaperStopOrderRecord(
                    smart_order_id=rec.smart_order_id,
                    client_order_id=rec.client_order_id,
                    symbol=rec.symbol,
                    side=rec.side,
                    quantity=sell_qty,
                    stop_price=rec.stop_price,
                    state="TRIGGERED",
                    created_at=rec.created_at,
                    fill_price=hit_fill_price,
                    fee_usdc=fee_usdc,
                )
                stops[oid] = updated_rec
                triggered.append(_to_stop_order(updated_rec))

            return balances, stops, triggered

        _, triggered_stops = self._store.mutate_paper_account(_mutator)
        return triggered_stops

    # Simulated order execution

    def _execute_virtual_fill(
        self,
        *,
        symbol: str,
        side: str,
        quantity: Decimal,
        fill_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        norm_side = validate_order_side(side)
        base_asset, quote_asset = split_symbol(symbol, self._quote_currency)
        fee_rate = self._paper_cfg.taker_fee_pct
        order_id = f"paper_ord_{uuid.uuid4().hex[:12]}"

        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], OrderFill]:
            balances = dict(acct.balances)
            stops = dict(acct.stop_orders)

            if norm_side == "BUY":
                notional = quantity * fill_price
                fee = notional * fee_rate
                total_cost = notional + fee
                free_quote = balances.get(quote_asset, Decimal("0"))
                if free_quote < total_cost or quantity <= Decimal("0"):
                    return (
                        balances,
                        stops,
                        OrderFill(
                            order_id=order_id,
                            client_order_id=client_order_id,
                            symbol=symbol,
                            side=norm_side,
                            filled_qty=Decimal("0"),
                            avg_price=Decimal("0"),
                            fee=Decimal("0"),
                            fee_currency=quote_asset,
                            status="CANCELED",
                        ),
                    )
                balances[quote_asset] = free_quote - total_cost
                balances[base_asset] = balances.get(base_asset, Decimal("0")) + quantity
                return (
                    balances,
                    stops,
                    OrderFill(
                        order_id=order_id,
                        client_order_id=client_order_id,
                        symbol=symbol,
                        side=norm_side,
                        filled_qty=quantity,
                        avg_price=fill_price,
                        fee=fee,
                        fee_currency=quote_asset,
                        status="FILLED",
                    ),
                )

            avail_base = balances.get(base_asset, Decimal("0"))
            sell_qty = min(avail_base, quantity)
            if sell_qty <= Decimal("0"):
                return (
                    balances,
                    stops,
                    OrderFill(
                        order_id=order_id,
                        client_order_id=client_order_id,
                        symbol=symbol,
                        side=norm_side,
                        filled_qty=Decimal("0"),
                        avg_price=Decimal("0"),
                        fee=Decimal("0"),
                        fee_currency=quote_asset,
                        status="CANCELED",
                    ),
                )
            gross = sell_qty * fill_price
            fee = gross * fee_rate
            net_proceeds = gross - fee
            balances[base_asset] = max(Decimal("0"), avail_base - sell_qty)
            balances[quote_asset] = balances.get(quote_asset, Decimal("0")) + net_proceeds
            return (
                balances,
                stops,
                OrderFill(
                    order_id=order_id,
                    client_order_id=client_order_id,
                    symbol=symbol,
                    side=norm_side,
                    filled_qty=sell_qty,
                    avg_price=fill_price,
                    fee=fee,
                    fee_currency=quote_asset,
                    status="FILLED",
                ),
            )

        _, fill = self._store.mutate_paper_account(_mutator)
        return fill

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        norm_side = validate_order_side(side)
        book = self.get_orderbook_top(symbol)
        slip_rate = self._paper_cfg.slippage_pct

        if norm_side == "BUY":
            if book.best_ask <= Decimal("0") or book.best_ask > limit_price:
                return OrderFill(
                    order_id=f"paper_ord_{uuid.uuid4().hex[:12]}",
                    client_order_id=client_order_id,
                    symbol=symbol,
                    side=norm_side,
                    filled_qty=Decimal("0"),
                    avg_price=Decimal("0"),
                    fee=Decimal("0"),
                    fee_currency=self._quote_currency,
                    status="CANCELED",
                )
            fill_price = min(limit_price, book.best_ask * (Decimal("1") + slip_rate))
        else:
            if book.best_bid <= Decimal("0") or book.best_bid < limit_price:
                return OrderFill(
                    order_id=f"paper_ord_{uuid.uuid4().hex[:12]}",
                    client_order_id=client_order_id,
                    symbol=symbol,
                    side=norm_side,
                    filled_qty=Decimal("0"),
                    avg_price=Decimal("0"),
                    fee=Decimal("0"),
                    fee_currency=self._quote_currency,
                    status="CANCELED",
                )
            fill_price = max(limit_price, book.best_bid * (Decimal("1") - slip_rate))

        return self._execute_virtual_fill(
            symbol=symbol,
            side=norm_side,
            quantity=quantity,
            fill_price=fill_price,
            client_order_id=client_order_id,
        )

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Simulate MARKET order (BUY treats `quantity` as quote amount; SELL treats `quantity` as base qty)."""
        norm_side = validate_order_side(side)
        book = self.get_orderbook_top(symbol)
        slip_rate = self._paper_cfg.slippage_pct
        fill_price = (
            book.best_ask * (Decimal("1") + slip_rate)
            if norm_side == "BUY"
            else book.best_bid * (Decimal("1") - slip_rate)
        )
        if fill_price <= Decimal("0"):
            raise ValueError(f"Non-positive top-of-book price for {symbol} {norm_side}: {fill_price}")
        exec_qty = (quantity / fill_price) if norm_side == "BUY" else quantity
        return self._execute_virtual_fill(
            symbol=symbol,
            side=norm_side,
            quantity=exec_qty,
            fill_price=fill_price,
            client_order_id=client_order_id,
        )

    # Virtual protective STOP Smart Orders

    def create_stop_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        smart_id = f"paper_stop_{uuid.uuid4().hex[:12]}"
        norm_side = validate_order_side(side)
        now = self._now_fn()

        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], StopOrder]:
            stops = dict(acct.stop_orders)
            rec = PaperStopOrderRecord(
                smart_order_id=smart_id,
                client_order_id=client_order_id,
                symbol=symbol,
                side=norm_side,
                quantity=quantity,
                stop_price=stop_price,
                state="PENDING",
                created_at=now,
            )
            stops[smart_id] = rec
            return dict(acct.balances), stops, _to_stop_order(rec)

        _, stop_order = self._store.mutate_paper_account(_mutator)
        return stop_order

    def replace_stop_order(
        self,
        smart_order_id: str,
        new_stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        now = self._now_fn()

        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], StopOrder]:
            stops = dict(acct.stop_orders)
            old = stops.get(smart_order_id)
            if old is None or old.state != "PENDING":
                raise ValueError(f"Paper stop order {smart_order_id!r} is not active")
            stops.pop(smart_order_id, None)
            new_id = f"paper_stop_{uuid.uuid4().hex[:12]}"
            new_rec = PaperStopOrderRecord(
                smart_order_id=new_id,
                client_order_id=client_order_id,
                symbol=old.symbol,
                side=old.side,
                quantity=old.quantity,
                stop_price=new_stop_price,
                state="PENDING",
                created_at=now,
            )
            stops[new_id] = new_rec
            return dict(acct.balances), stops, _to_stop_order(new_rec)

        _, stop_order = self._store.mutate_paper_account(_mutator)
        return stop_order

    def cancel_stop_order(self, smart_order_id: str) -> None:
        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], None]:
            stops = dict(acct.stop_orders)
            rec = stops.get(smart_order_id)
            if rec is not None and rec.state == "PENDING":
                stops.pop(smart_order_id, None)
            return dict(acct.balances), stops, None

        self._store.mutate_paper_account(_mutator)

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        # PaperAdapter executes IOC/MARKET immediately, so no resting standard limit orders exist.
        return None

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        target = set(symbols) if symbols else None

        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], None]:
            stops = dict(acct.stop_orders)
            for oid, rec in list(stops.items()):
                if rec.state != "PENDING":
                    continue
                if target is not None and rec.symbol not in target:
                    continue
                stops.pop(oid, None)
            return dict(acct.balances), stops, None

        self._store.mutate_paper_account(_mutator)

    def prune_settled_stops(self, smart_order_ids: Sequence[str]) -> None:
        """Remove reconciled TRIGGERED virtual stops from paper_state/account to keep it bounded."""
        target = set(smart_order_ids)
        if not target:
            return

        def _mutator(
            acct: PaperAccountDoc,
        ) -> tuple[dict[str, Decimal], dict[str, PaperStopOrderRecord], None]:
            stops = {
                oid: rec
                for oid, rec in acct.stop_orders.items()
                if not (oid in target and rec.state != "PENDING")
            }
            return dict(acct.balances), stops, None

        self._store.mutate_paper_account(_mutator)

    def list_open_stop_orders(self) -> list[StopOrder]:
        acct = self._store.load_paper_account()
        return [_to_stop_order(rec) for rec in acct.stop_orders.values() if rec.state == "PENDING"]

    def get_stop_order(self, smart_order_id: str) -> StopOrder | None:
        acct = self._store.load_paper_account()
        rec = acct.stop_orders.get(smart_order_id)
        return _to_stop_order(rec) if rec is not None else None
