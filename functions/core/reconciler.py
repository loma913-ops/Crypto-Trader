"""Exchange-to-Firestore state reconciliation, cashflow HWM adjustment, and dust checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable
import uuid

from adapters.base import Candle, ExchangeAdapter, MarketRules, StopOrder, split_symbol
from config import AgentConfig
from core.risk import CircuitBreakerStatus, evaluate_circuit_breakers
from ops.clock import midnight_utc, utc_now
from ops.store import (
    CashflowDoc,
    CycleSnapshot,
    FirestoreStore,
    PortfolioStateDoc,
    PositionDoc,
    PositionEventDoc,
    RuntimeConfigDoc,
)


@dataclass(frozen=True)
class ReconciliationResult:
    """Outcome of reconciling exchange balances, Smart Orders, cashflows, and breakers."""

    equity_usdc: Decimal
    free_usdc: Decimal
    hwm_usdc: Decimal
    daily_baseline_usdc: Decimal
    daily_baseline_at: datetime
    triggered_stops: tuple[str, ...]
    synced_cashflows: int
    mismatch_symbols: tuple[str, ...]
    circuit_breaker: CircuitBreakerStatus
    halted_now: bool
    alerts: tuple[str, ...]
    runtime: RuntimeConfigDoc
    portfolio: PortfolioStateDoc
    positions: dict[str, PositionDoc]


def reconcile_state(
    *,
    config: AgentConfig,
    adapter: ExchangeAdapter,
    store: FirestoreStore,
    snapshot: CycleSnapshot,
    candles_by_symbol: dict[str, list[Candle]],
    market_rules: dict[str, MarketRules],
    now_fn: Callable[[], datetime] = utc_now,
) -> ReconciliationResult:
    """Reconcile exchange balances, wallet activity, off-cycle stops, dust, and circuit breakers."""
    now = now_fn()
    quote = config.exchange.quote_currency.upper()
    alerts: list[str] = []
    positions = dict(snapshot.positions)
    runtime = snapshot.runtime
    portfolio = snapshot.portfolio

    # 1. In SHADOW mode, settle any intrabar virtual STOP hits first before reading balances.
    virtual_triggered_by_id: dict[str, StopOrder] = {}
    eval_virtual = getattr(adapter, "evaluate_virtual_stops", None)
    if callable(eval_virtual):
        for stop in eval_virtual(candles_by_symbol):
            virtual_triggered_by_id[stop.smart_order_id] = stop

    balances = adapter.get_balances()
    open_stops = adapter.list_open_stop_orders()
    open_stops_by_id = {s.smart_order_id: s for s in open_stops}

    # Latest close price & candle timestamp per symbol for valuation and cooldown alignment.
    latest_price_by_sym: dict[str, Decimal] = {}
    latest_close_dt_by_sym: dict[str, datetime] = {}
    for sym in config.exchange.watchlist:
        candles = candles_by_symbol.get(sym) or []
        if candles:
            latest_price_by_sym[sym] = candles[-1].close
            latest_close_dt_by_sym[sym] = datetime.fromtimestamp(
                candles[-1].close_time_ms / 1000, tz=timezone.utc
            )
        else:
            pos = positions.get(sym)
            if pos is not None and pos.entry_price > Decimal("0"):
                latest_price_by_sym[sym] = pos.entry_price
            latest_close_dt_by_sym[sym] = now

    # 2. Reconcile external deposits/withdrawals in CANARY/LIVE mode to protect HWM from cashflows.
    hwm_usdc = portfolio.hwm_usdc
    daily_baseline_usdc = portfolio.daily_baseline_usdc
    daily_baseline_at = portfolio.daily_baseline_at
    synced_cashflows = 0

    if runtime.mode != "SHADOW":
        lookback_ms = config.exchange.wallet_sync_lookback_seconds * 1000
        start_ms = max(0, int(portfolio.last_wallet_sync_at.timestamp() * 1000) - lookback_ms)
        end_ms = int(now.timestamp() * 1000)
        activities = adapter.get_wallet_activity(start_ms, end_ms)
        net_cashflow_usdc = Decimal("0")
        allowed_assets = {quote, *(split_symbol(s, quote)[0] for s in config.exchange.watchlist)}

        for act in activities:
            if act.status.upper() != "COMPLETED":
                continue
            act_asset = act.asset.upper()
            cf_type = act.activity_type.upper()
            completed_dt = datetime.fromtimestamp(act.timestamp_ms / 1000, tz=timezone.utc)

            if act_asset not in allowed_assets:
                inserted = store.record_cashflow_if_new(
                    CashflowDoc(
                        tx_id=act.tx_id,
                        type=cf_type,
                        asset=act_asset,
                        amount=act.amount,
                        usdc_value=Decimal("0"),
                        exchange_completed_at=completed_dt,
                    )
                )
                if inserted:
                    alerts.append(
                        f"Non-watchlist cashflow {act.tx_id} ({act_asset} {act.amount}) recorded; excluded from HWM."
                    )
                continue

            if act_asset == quote:
                usdc_val = act.amount
            else:
                pair = f"{act_asset}_{quote}"
                spot_price = latest_price_by_sym.get(pair)
                if spot_price is None:
                    alerts.append(
                        f"Cashflow {act.tx_id} ({act_asset}) skipped: no {pair} price available."
                    )
                    continue
                usdc_val = act.amount * spot_price

            inserted = store.record_cashflow_if_new(
                CashflowDoc(
                    tx_id=act.tx_id,
                    type=cf_type,
                    asset=act_asset,
                    amount=act.amount,
                    usdc_value=usdc_val,
                    exchange_completed_at=completed_dt,
                )
            )
            if inserted:
                synced_cashflows += 1
                if cf_type == "DEPOSIT":
                    net_cashflow_usdc += usdc_val
                    alerts.append(f"Cashflow synced: +{usdc_val:.2f} {quote} ({act_asset} deposit)")
                elif cf_type == "WITHDRAWAL":
                    net_cashflow_usdc -= usdc_val
                    alerts.append(f"Cashflow synced: -{usdc_val:.2f} {quote} ({act_asset} withdrawal)")

        if net_cashflow_usdc != Decimal("0"):
            hwm_usdc = max(Decimal("0"), hwm_usdc + net_cashflow_usdc)
            daily_baseline_usdc = max(Decimal("0"), daily_baseline_usdc + net_cashflow_usdc)

    # 3. Detect off-cycle Smart Order triggers and unprotected OPEN positions.
    triggered_stops: list[str] = []
    pruned_virtual_ids: list[str] = []
    unprotected_reasons: list[str] = []
    cooldown_interval_seconds = (
        config.strategy.mtf.regime_interval_seconds
        if config.strategy.mtf.enabled
        else config.exchange.candle_interval_seconds
    )
    cooldown_delta = timedelta(
        seconds=config.strategy.common.reentry_cooldown_bars * cooldown_interval_seconds
    )

    for sym, pos in list(positions.items()):
        if pos.status != "OPEN":
            continue
        rules = market_rules.get(sym)
        if rules is None:
            raise ValueError(f"Missing MarketRules for symbol {sym!r} during reconciliation")
        base_code = rules.base_asset.upper()
        bal = balances.get(base_code)
        bal_total = bal.total if bal else Decimal("0")
        mark_price = latest_price_by_sym.get(sym, pos.entry_price)
        min_amt = rules.min_amount

        stop_info: StopOrder | None = virtual_triggered_by_id.get(pos.smart_order_id)
        if stop_info is None and pos.smart_order_id:
            if pos.smart_order_id in open_stops_by_id:
                stop_info = open_stops_by_id[pos.smart_order_id]
            else:
                stop_info = adapter.get_stop_order(pos.smart_order_id)

        balance_gone = (
            bal_total <= Decimal("0")
            if mark_price <= Decimal("0")
            else (bal_total * mark_price) < min_amt
        )
        stop_triggered = stop_info is not None and stop_info.state == "TRIGGERED"
        stop_missing_and_flat = balance_gone and (stop_info is None or stop_info.state != "PENDING")

        if stop_triggered or stop_missing_and_flat:
            exit_price = (
                stop_info.fill_price
                if (stop_info is not None and stop_info.fill_price is not None)
                else pos.stop_price
            )
            exit_fee = (
                stop_info.fee_usdc
                if (stop_info is not None and stop_info.fee_usdc is not None)
                else Decimal("0")
            )
            sell_qty = (
                stop_info.quantity
                if (stop_info is not None and stop_info.quantity > Decimal("0"))
                else pos.qty
            )
            net_proceeds = (sell_qty * exit_price) - exit_fee
            cost_basis = (pos.qty * pos.entry_price) + pos.entry_fee_usdc
            realized_pnl = net_proceeds - cost_basis
            cooldown_until = latest_close_dt_by_sym.get(sym, now) + cooldown_delta

            updated_pos = store.upsert_position_and_event(
                sym,
                pos.revision,
                status="FLAT",
                strategy_name="",
                qty=Decimal("0"),
                entry_price=Decimal("0"),
                entry_fee_usdc=Decimal("0"),
                entry_at=None,
                smart_order_id="",
                stop_price=Decimal("0"),
                initial_stop_price=Decimal("0"),
                cooldown_until_candle_at=cooldown_until,
                event=PositionEventDoc(
                    event_id=f"stop_{uuid.uuid4().hex[:12]}",
                    event_type="EXIT_STOP_TRIGGERED",
                    strategy_name=pos.strategy_name,
                    exit_reason="STOP_TRIGGERED",
                    qty=sell_qty,
                    price=exit_price,
                    fee_usdc=exit_fee,
                    realized_pnl_usdc=realized_pnl,
                    smart_order_id=pos.smart_order_id,
                    client_order_id=stop_info.client_order_id if stop_info else "",
                ),
            )
            positions[sym] = updated_pos
            triggered_stops.append(sym)
            if pos.smart_order_id in virtual_triggered_by_id:
                pruned_virtual_ids.append(pos.smart_order_id)
            alerts.append(
                f"STOP TRIGGERED {sym}: sold {sell_qty} @ {exit_price:.4f} (PnL {realized_pnl:+.2f} {quote})"
            )
        elif stop_info is None or stop_info.state != "PENDING":
            state_label = stop_info.state if stop_info is not None else "MISSING"
            unprotected_reasons.append(f"{sym}:{state_label}")

    prune_fn = getattr(adapter, "prune_settled_stops", None)
    if callable(prune_fn) and pruned_virtual_ids:
        prune_fn(pruned_virtual_ids)

    # 4. Enforce minAmount dust boundary & compute total mark-to-market equity.
    quote_bal = balances.get(quote)
    free_usdc = quote_bal.available if quote_bal else Decimal("0")
    equity_usdc = quote_bal.total if quote_bal else Decimal("0")
    mismatch_symbols: list[str] = []

    for sym in config.exchange.watchlist:
        rules = market_rules.get(sym)
        if rules is None:
            raise ValueError(f"Missing MarketRules for symbol {sym!r} during reconciliation")
        base_code = rules.base_asset.upper()
        bal = balances.get(base_code)
        bal_total = bal.total if bal else Decimal("0")
        mark_price = latest_price_by_sym.get(sym)
        if mark_price is None:
            if bal_total > Decimal("0"):
                alerts.append(
                    f"Unable to value non-zero balance for {sym} ({bal_total} {base_code}): no closed candle price available."
                )
            continue
        notional = bal_total * mark_price
        equity_usdc += notional

        pos = positions.get(sym)
        min_amt = rules.min_amount
        if pos is not None and pos.status == "FLAT" and notional >= min_amt:
            mismatch_symbols.append(sym)

    # 5. Reset daily baseline on UTC day boundary (after cashflow adjustment) and update HWM.
    if now.date() > daily_baseline_at.astimezone(timezone.utc).date():
        daily_baseline_usdc = equity_usdc
        daily_baseline_at = midnight_utc(now)

    if equity_usdc > hwm_usdc:
        hwm_usdc = equity_usdc

    # 6. Evaluate financial and operational circuit breakers.
    cb = evaluate_circuit_breakers(
        equity_usdc=equity_usdc,
        daily_baseline_usdc=daily_baseline_usdc,
        hwm_usdc=hwm_usdc,
        consecutive_errors=portfolio.consecutive_errors,
        risk_cfg=config.risk,
    )

    halt_triggered = cb.halted
    halt_type = cb.halt_type
    halt_reason = cb.halt_reason

    if mismatch_symbols and not halt_triggered:
        halt_triggered = True
        halt_type = "OPERATIONAL"
        halt_reason = f"UNEXPLAINED_BALANCE: {','.join(mismatch_symbols)} >= minAmount"
    elif unprotected_reasons and not halt_triggered:
        halt_triggered = True
        halt_type = "OPERATIONAL"
        halt_reason = f"UNPROTECTED_OPEN_POSITION: {','.join(unprotected_reasons)}"

    halted_now = False
    if halt_triggered and not runtime.halted:
        runtime = store.update_runtime_config(
            runtime.revision,
            halted=True,
            halt_type=halt_type,
            halt_reason=halt_reason,
        )
        # Cancel resting standard limit orders while leaving active protective Smart Orders intact.
        adapter.cancel_all_open_orders(config.exchange.watchlist)
        halted_now = True
        alerts.append(f"HALTED_SOFT ({halt_type}): {halt_reason}")

    portfolio = store.update_portfolio_state(
        portfolio.revision,
        equity_usdc=equity_usdc,
        free_usdc=free_usdc,
        hwm_usdc=hwm_usdc,
        daily_baseline_usdc=daily_baseline_usdc,
        daily_baseline_at=daily_baseline_at,
        last_wallet_sync_at=now,
    )

    return ReconciliationResult(
        equity_usdc=equity_usdc,
        free_usdc=free_usdc,
        hwm_usdc=hwm_usdc,
        daily_baseline_usdc=daily_baseline_usdc,
        daily_baseline_at=daily_baseline_at,
        triggered_stops=tuple(triggered_stops),
        synced_cashflows=synced_cashflows,
        mismatch_symbols=tuple(mismatch_symbols),
        circuit_breaker=cb,
        halted_now=halted_now,
        alerts=tuple(alerts),
        runtime=runtime,
        portfolio=portfolio,
        positions=positions,
    )
