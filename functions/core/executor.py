"""Strategy-agnostic trading cycle orchestrator and emergency flatten executor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import time
from typing import Any, Callable
import uuid

from adapters.base import Candle, CurrencyHealth, ExchangeAdapter, OrderFill, StopOrder
from config import AgentConfig
from core.reconciler import ReconciliationResult, reconcile_state
from core.risk import (
    adjust_free_quote_for_entry_fee,
    calculate_position_size,
    compute_open_position_risk_usdc,
    evaluate_circuit_breakers,
    floor_to_scale,
)
from core.strategies.base import EntryCandidate, ExitSignal, RatchetSignal, rank_entry_candidates
from core.strategies.mtf import (
    evaluate_mtf_entry,
    evaluate_mtf_open,
    is_leader_regime_allowed,
    latest_closed_regime_index,
)
from core.strategies.registry import build_strategy
from llm.news_fetcher import NewsFetcher
from llm.veto_gate import LlmVetoGate
from ops.clock import utc_now
from ops.store import (
    CycleRecordDoc,
    CycleSnapshot,
    FirestoreStore,
    LlmDecisionDoc,
    PositionEventDoc,
)


_LATEST_CLOSED_CANDLE_BUFFER = 2


def _client_order_id(prefix: str, symbol: str) -> str:
    # Kraken free-text cl_ord_id is capped at 18 ASCII characters.
    clean_prefix = prefix.strip()[:4]
    return f"{clean_prefix}_{uuid.uuid4().hex[:12]}"


def _fee_in_quote(fill: OrderFill, quote_currency: str) -> Decimal:
    if fill.fee_currency.upper() == quote_currency.upper():
        return fill.fee
    return fill.fee * fill.avg_price


@dataclass(frozen=True)
class CycleExecutionResult:
    """Summary of a completed trading cycle execution."""

    cycle_id: str
    strategy_name: str
    equity_usdc: Decimal
    signals: tuple[dict[str, Any], ...]
    actions: tuple[dict[str, Any], ...]
    errors: tuple[str, ...]
    alerts: tuple[str, ...]
    should_notify: bool
    is_heartbeat: bool
    notification_text: str


@dataclass(frozen=True)
class FlattenResult:
    """Summary of an operator-confirmed /flatten emergency liquidation."""

    liquidated_symbols: tuple[str, ...]
    errors: tuple[str, ...]
    summary_text: str


def _format_cycle_notification(
    *,
    mode: str,
    strategy_name: str,
    equity_usdc: Decimal,
    free_usdc: Decimal,
    hwm_usdc: Decimal,
    open_positions_count: int,
    alerts: list[str],
    errors: list[str],
    is_heartbeat: bool,
) -> str:
    dd_pct = (
        ((hwm_usdc - equity_usdc) / hwm_usdc) * Decimal("100")
        if hwm_usdc > Decimal("0") and equity_usdc < hwm_usdc
        else Decimal("0")
    )
    header = (
        f"[{mode}] Crypto-Trader Daily Heartbeat ({strategy_name})"
        if is_heartbeat and not alerts and not errors
        else f"[{mode}] Crypto-Trader Alert ({strategy_name})"
    )
    lines = [
        header,
        f"Equity: {equity_usdc:.2f} | Free: {free_usdc:.2f} | DD: {dd_pct:.2f}% | Open: {open_positions_count}",
    ]
    for msg in alerts:
        lines.append(f"- {msg}")
    for err in errors:
        lines.append(f"! ERROR: {err}")
    return "\n".join(lines)


def run_trading_cycle(
    *,
    config: AgentConfig,
    adapter: ExchangeAdapter,
    store: FirestoreStore,
    news_fetcher: NewsFetcher,
    veto_gate: LlmVetoGate,
    notifier: Callable[[str], None] | None = None,
    now_fn: Callable[[], datetime] = utc_now,
    sleeper: Callable[[float], None] = time.sleep,
    perf_counter: Callable[[], float] = time.perf_counter,
) -> CycleExecutionResult:
    """Execute one complete, lock-protected trading evaluation cycle."""
    start_perf = perf_counter()
    now = now_fn()
    cycle_id = f"cyc_{now.strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:6]}"
    holder_id = f"cycle_{cycle_id}"

    lock = store.acquire_lock(holder_id, config.execution.lock_ttl_seconds)
    signals_log: list[dict[str, Any]] = []
    actions_log: list[dict[str, Any]] = []
    errors_log: list[str] = []
    alerts: list[str] = []

    quote = config.exchange.quote_currency.upper()
    watchlist = config.exchange.watchlist
    strategy = build_strategy(config.strategy)
    equity_for_record = Decimal("0")
    ref_candle_close_dt = now

    try:
        snapshot = store.load_cycle_snapshot(watchlist)
        equity_for_record = snapshot.portfolio.equity_usdc

        try:
            market_rules = adapter.get_market_rules(watchlist)
            all_assets = [quote, *(rules.base_asset for rules in market_rules.values())]
            currency_health = adapter.get_currency_health(list(dict.fromkeys(all_assets)))
            quote_health: CurrencyHealth | None = currency_health.get(quote)

            mtf_enabled = config.strategy.mtf.enabled
            healthy_symbols: list[str] = []
            candles_by_symbol: dict[str, list[Candle]] = {}
            regime_candles_by_symbol: dict[str, list[Candle]] = {}
            now_ms = int(now.timestamp() * 1000)
            candle_limit = strategy.warmup_bars + _LATEST_CLOSED_CANDLE_BUFFER

            for sym in watchlist:
                rules = market_rules[sym]
                base_health = currency_health.get(rules.base_asset.upper())
                base_ok = base_health is not None and base_health.trading_enabled
                quote_ok = quote_health is not None and quote_health.trading_enabled
                if not rules.is_tradable or not base_ok or not quote_ok:
                    alerts.append(
                        f"Pair degraded ({sym}: market={rules.state}, base_ok={base_ok}, quote_ok={quote_ok}); skipped."
                    )
                    continue

                raw_candles = adapter.get_candles(
                    sym,
                    config.exchange.candle_interval,
                    candle_limit,
                    end_time_ms=now_ms,
                )
                closed_candles = [c for c in raw_candles if c.close_time_ms <= now_ms]
                if len(closed_candles) < strategy.warmup_bars + 1:
                    errors_log.append(
                        f"{sym}: insufficient closed candles ({len(closed_candles)} < {strategy.warmup_bars + 1})"
                    )
                    continue

                if mtf_enabled:
                    raw_regime = adapter.get_candles(
                        sym,
                        config.strategy.mtf.regime_interval,
                        candle_limit,
                        end_time_ms=now_ms,
                    )
                    closed_regime = [c for c in raw_regime if c.close_time_ms <= now_ms]
                    if len(closed_regime) < strategy.warmup_bars + 1:
                        errors_log.append(
                            f"{sym}: insufficient closed {config.strategy.mtf.regime_interval} candles "
                            f"({len(closed_regime)} < {strategy.warmup_bars + 1})"
                        )
                        continue
                    regime_candles_by_symbol[sym] = closed_regime

                candles_by_symbol[sym] = closed_candles
                healthy_symbols.append(sym)

            if candles_by_symbol:
                latest_ts_ms = max(cs[-1].close_time_ms for cs in candles_by_symbol.values())
                ref_candle_close_dt = datetime.fromtimestamp(latest_ts_ms / 1000, tz=timezone.utc)

            # 1 & 2. Reconcile state, cashflows, off-cycle stops, dust boundary, and circuit breakers.
            recon: ReconciliationResult = reconcile_state(
                config=config,
                adapter=adapter,
                store=store,
                snapshot=snapshot,
                candles_by_symbol=candles_by_symbol,
                market_rules=market_rules,
                now_fn=now_fn,
            )
            runtime = recon.runtime
            portfolio = recon.portfolio
            positions = dict(recon.positions)
            alerts.extend(recon.alerts)
            equity_for_record = recon.equity_usdc
            free_usdc = recon.free_usdc

            # Prepare causal indicators for healthy symbols.
            prepared_by_sym = {
                sym: strategy.prepare(candles_by_symbol[sym])
                for sym in healthy_symbols
            }
            regime_prepared_by_sym = (
                {
                    sym: strategy.prepare(regime_candles_by_symbol[sym])
                    for sym in healthy_symbols
                }
                if mtf_enabled
                else {}
            )

            # 4. Manage Open Positions First (Exits & Stop Ratchets).
            exited_this_cycle: set[str] = set()
            for sym in healthy_symbols:
                pos = positions[sym]
                if pos.status != "OPEN":
                    continue
                candles = candles_by_symbol[sym]
                bar_idx = len(candles) - 1
                rules = market_rules[sym]
                entry_ms = int(pos.entry_at.timestamp() * 1000) if pos.entry_at is not None else 0
                peak_px = max(
                    [pos.entry_price]
                    + [c.high for c in candles if c.close_time_ms >= entry_ms]
                )
                if mtf_enabled:
                    regime_candles = regime_candles_by_symbol[sym]
                    regime_idx = latest_closed_regime_index(candles[bar_idx], regime_candles)
                    decision = evaluate_mtf_open(
                        strategy=strategy,
                        symbol=sym,
                        entry_candle=candles[bar_idx],
                        regime_candles=regime_candles,
                        regime_bar_index=regime_idx,
                        regime_prepared=regime_prepared_by_sym[sym],
                        current_stop_price=pos.stop_price,
                        tick_size=rules.tick_size,
                        entry_price=pos.entry_price,
                        initial_stop_price=pos.initial_stop_price,
                        peak_price=peak_px,
                    )
                else:
                    decision = strategy.evaluate_open(
                        symbol=sym,
                        candles=candles,
                        bar_index=bar_idx,
                        prepared=prepared_by_sym[sym],
                        current_stop_price=pos.stop_price,
                        tick_size=rules.tick_size,
                        entry_price=pos.entry_price,
                        initial_stop_price=pos.initial_stop_price,
                        peak_price=peak_px,
                    )

                if isinstance(decision, ExitSignal):
                    signals_log.append(
                        {"type": "EXIT", "symbol": sym, "reason": decision.reason, "close": str(decision.close)}
                    )
                    if pos.smart_order_id:
                        adapter.cancel_stop_order(pos.smart_order_id)

                    book = adapter.get_orderbook_top(sym)
                    limit_price = floor_to_scale(
                        book.best_bid * (Decimal("1") - config.execution.ioc_slippage_cap_pct),
                        rules.price_scale,
                    )
                    sell_qty = floor_to_scale(pos.qty, rules.quantity_scale)
                    ioc_cid = _client_order_id("ext", sym)
                    fill = adapter.place_ioc_limit_order(sym, "SELL", sell_qty, limit_price, ioc_cid)

                    total_sold = fill.filled_qty
                    total_proceeds = fill.filled_qty * fill.avg_price
                    total_fee = _fee_in_quote(fill, quote)

                    remaining = max(Decimal("0"), sell_qty - fill.filled_qty)
                    if (remaining * book.best_bid) >= rules.min_amount:
                        mkt_qty = floor_to_scale(remaining, rules.quantity_scale)
                        if mkt_qty > Decimal("0"):
                            mkt_cid = _client_order_id("extm", sym)
                            mkt_fill = adapter.place_market_order(sym, "SELL", mkt_qty, mkt_cid)
                            total_sold += mkt_fill.filled_qty
                            total_proceeds += mkt_fill.filled_qty * mkt_fill.avg_price
                            total_fee += _fee_in_quote(mkt_fill, quote)

                    if sell_qty > Decimal("0") and total_sold <= Decimal("0"):
                        err_msg = f"{sym}: trend exit order unfilled (sell_qty={sell_qty})"
                        errors_log.append(err_msg)
                        actions_log.append({"action": "EXIT_ORDER_UNFILLED", "symbol": sym})
                        alerts.append(f"CRITICAL: {err_msg}; position remains OPEN and bot HALTED_SOFT.")
                        if not runtime.halted:
                            runtime = store.update_runtime_config(
                                runtime.revision,
                                halted=True,
                                halt_type="OPERATIONAL",
                                halt_reason=f"EXIT_ORDER_UNFILLED:{sym}",
                            )
                        continue

                    remaining_after_exit = max(Decimal("0"), sell_qty - total_sold)
                    if sell_qty > Decimal("0") and (remaining_after_exit * book.best_bid) >= rules.min_amount:
                        rem_qty = floor_to_scale(remaining_after_exit, rules.quantity_scale)
                        avg_exit_price = (
                            total_proceeds / total_sold if total_sold > Decimal("0") else book.best_bid
                        )
                        net_proceeds = total_proceeds - total_fee
                        sold_ratio = (total_sold / pos.qty) if pos.qty > Decimal("0") else Decimal("1")
                        sold_entry_fee = pos.entry_fee_usdc * sold_ratio
                        rem_entry_fee = max(Decimal("0"), pos.entry_fee_usdc - sold_entry_fee)
                        partial_cost_basis = (total_sold * pos.entry_price) + sold_entry_fee
                        partial_pnl = net_proceeds - partial_cost_basis

                        positions[sym] = store.upsert_position_and_event(
                            sym,
                            pos.revision,
                            status="OPEN",
                            strategy_name=pos.strategy_name,
                            qty=rem_qty,
                            entry_price=pos.entry_price,
                            entry_fee_usdc=rem_entry_fee,
                            entry_at=pos.entry_at,
                            smart_order_id="",
                            stop_price=pos.stop_price,
                            initial_stop_price=pos.initial_stop_price,
                            cooldown_until_candle_at=pos.cooldown_until_candle_at,
                            event=PositionEventDoc(
                                event_id=f"exit_{uuid.uuid4().hex[:12]}",
                                event_type="EXIT_TREND",
                                strategy_name=pos.strategy_name or strategy.name,
                                exit_reason=f"{decision.reason}_PARTIAL_UNFILLED",
                                qty=total_sold,
                                price=avg_exit_price,
                                fee_usdc=total_fee,
                                realized_pnl_usdc=partial_pnl,
                                smart_order_id=pos.smart_order_id,
                                client_order_id=ioc_cid,
                            ),
                        )
                        free_usdc += net_proceeds
                        err_msg = (
                            f"{sym}: trend exit partially unfilled (sold {total_sold}/{sell_qty}, "
                            f"remaining {rem_qty})"
                        )
                        errors_log.append(err_msg)
                        actions_log.append(
                            {
                                "action": "EXIT_ORDER_PARTIAL_UNFILLED",
                                "symbol": sym,
                                "sold_qty": str(total_sold),
                                "remaining_qty": str(rem_qty),
                            }
                        )
                        alerts.append(
                            f"CRITICAL: {err_msg}; position remains OPEN (unprotected) and bot HALTED_SOFT."
                        )
                        if not runtime.halted:
                            runtime = store.update_runtime_config(
                                runtime.revision,
                                halted=True,
                                halt_type="OPERATIONAL",
                                halt_reason=f"EXIT_ORDER_PARTIAL_UNFILLED:{sym}",
                            )
                        continue

                    avg_exit_price = (
                        total_proceeds / total_sold if total_sold > Decimal("0") else book.best_bid
                    )
                    net_proceeds = total_proceeds - total_fee
                    cost_basis = (pos.qty * pos.entry_price) + pos.entry_fee_usdc
                    realized_pnl = net_proceeds - cost_basis

                    positions[sym] = store.upsert_position_and_event(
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
                        cooldown_until_candle_at=None,
                        event=PositionEventDoc(
                            event_id=f"exit_{uuid.uuid4().hex[:12]}",
                            event_type="EXIT_TREND",
                            strategy_name=pos.strategy_name or strategy.name,
                            exit_reason=decision.reason,
                            qty=total_sold,
                            price=avg_exit_price,
                            fee_usdc=total_fee,
                            realized_pnl_usdc=realized_pnl,
                            smart_order_id=pos.smart_order_id,
                            client_order_id=ioc_cid,
                        ),
                    )
                    free_usdc += net_proceeds
                    exited_this_cycle.add(sym)
                    actions_log.append(
                        {"action": "EXIT_TREND", "symbol": sym, "pnl": f"{realized_pnl:.2f}"}
                    )
                    alerts.append(
                        f"EXIT {sym} ({decision.reason}): sold {total_sold} @ {avg_exit_price:.4f} (PnL {realized_pnl:+.2f} {quote})"
                    )

                elif isinstance(decision, RatchetSignal):
                    floored_stop = floor_to_scale(decision.new_stop_price, rules.price_scale)
                    if floored_stop > pos.stop_price and pos.smart_order_id:
                        rat_cid = _client_order_id("rat", sym)
                        new_stop: StopOrder = adapter.replace_stop_order(
                            pos.smart_order_id, floored_stop, rat_cid
                        )
                        positions[sym] = store.upsert_position_and_event(
                            sym,
                            pos.revision,
                            status="OPEN",
                            strategy_name=pos.strategy_name,
                            qty=pos.qty,
                            entry_price=pos.entry_price,
                            entry_fee_usdc=pos.entry_fee_usdc,
                            entry_at=pos.entry_at,
                            smart_order_id=new_stop.smart_order_id,
                            stop_price=floored_stop,
                            initial_stop_price=pos.initial_stop_price,
                            cooldown_until_candle_at=pos.cooldown_until_candle_at,
                            event=PositionEventDoc(
                                event_id=f"rat_{uuid.uuid4().hex[:12]}",
                                event_type="STOP_RATCHETED",
                                strategy_name=pos.strategy_name or strategy.name,
                                exit_reason="",
                                qty=pos.qty,
                                price=floored_stop,
                                fee_usdc=Decimal("0"),
                                realized_pnl_usdc=Decimal("0"),
                                smart_order_id=new_stop.smart_order_id,
                                client_order_id=rat_cid,
                            ),
                        )
                        actions_log.append(
                            {"action": "STOP_RATCHETED", "symbol": sym, "stop": str(floored_stop)}
                        )
                        alerts.append(
                            f"STOP RATCHET {sym}: {pos.stop_price:.4f} -> {floored_stop:.4f}"
                        )

            # 5. Evaluate New Entries (Only if active, unpaused, unhalted).
            if not runtime.paused and not runtime.halted:
                leader_sym = config.strategy.common.leader_regime_symbol
                leader_enabled = config.strategy.common.leader_regime_enabled
                if leader_enabled and leader_sym in candles_by_symbol:
                    if mtf_enabled:
                        leader_candles = regime_candles_by_symbol[leader_sym]
                        leader_bar_idx = latest_closed_regime_index(
                            candles_by_symbol[leader_sym][-1], leader_candles
                        )
                        leader_prepared = regime_prepared_by_sym[leader_sym]
                    else:
                        leader_candles = candles_by_symbol[leader_sym]
                        leader_bar_idx = len(leader_candles) - 1
                        leader_prepared = prepared_by_sym[leader_sym]
                else:
                    leader_candles = None
                    leader_bar_idx = None
                    leader_prepared = None

                candidates: list[EntryCandidate] = []
                for sym in healthy_symbols:
                    pos = positions[sym]
                    if pos.status != "FLAT" or sym in exited_this_cycle:
                        continue
                    if not is_leader_regime_allowed(
                        strategy=strategy,
                        symbol=sym,
                        leader_regime_enabled=leader_enabled,
                        leader_regime_symbol=leader_sym,
                        leader_candles=leader_candles,
                        leader_bar_index=leader_bar_idx,
                        leader_prepared=leader_prepared,
                    ):
                        continue
                    candles = candles_by_symbol[sym]
                    bar_idx = len(candles) - 1
                    candle_close_dt = datetime.fromtimestamp(
                        candles[bar_idx].close_time_ms / 1000, tz=timezone.utc
                    )
                    cooldown_bars_rem = 0
                    if pos.cooldown_until_candle_at is not None and candle_close_dt < pos.cooldown_until_candle_at:
                        cooldown_bars_rem = 1

                    if mtf_enabled:
                        regime_candles = regime_candles_by_symbol[sym]
                        regime_idx = latest_closed_regime_index(candles[bar_idx], regime_candles)
                        cand = evaluate_mtf_entry(
                            strategy=strategy,
                            symbol=sym,
                            entry_candles=candles,
                            entry_bar_index=bar_idx,
                            entry_prepared=prepared_by_sym[sym],
                            regime_candles=regime_candles,
                            regime_bar_index=regime_idx,
                            regime_prepared=regime_prepared_by_sym[sym],
                            regime_interval=config.strategy.mtf.regime_interval,
                            allow_regime_bar_entry=config.strategy.mtf.allow_regime_bar_entry,
                            has_open_position=False,
                            cooldown_remaining_bars=cooldown_bars_rem,
                        )
                    else:
                        cand = strategy.evaluate_entry(
                            symbol=sym,
                            candles=candles,
                            bar_index=bar_idx,
                            prepared=prepared_by_sym[sym],
                            has_open_position=False,
                            cooldown_remaining_bars=cooldown_bars_rem,
                        )
                    if cand is not None:
                        candidates.append(cand)
                        signals_log.append(
                            {
                                "type": "ENTRY_CANDIDATE",
                                "symbol": sym,
                                "score": f"{cand.breakout_score:.4f}",
                                "close": str(cand.close),
                            }
                        )

                ranked = rank_entry_candidates(candidates, watchlist)
                effective_equity = (
                    min(recon.equity_usdc, runtime.max_capital_override_usdc)
                    if runtime.max_capital_override_usdc is not None
                    else recon.equity_usdc
                )
                fee_rate = (
                    config.paper.taker_fee_pct
                    if runtime.mode == "SHADOW"
                    else config.exchange.fee_estimate_pct
                )
                mark_prices_by_sym: dict[str, Decimal] = {
                    s: candles_by_symbol[s][-1].close for s in candles_by_symbol
                }

                for cand in ranked:
                    sym = cand.symbol
                    rules = market_rules[sym]
                    book = adapter.get_orderbook_top(sym)
                    floored_stop = floor_to_scale(cand.initial_stop_price, rules.price_scale)
                    if floored_stop <= Decimal("0") or floored_stop >= book.best_ask:
                        actions_log.append({"action": "SKIPPED_INVALID_STOP", "symbol": sym})
                        continue

                    open_count = sum(1 for p in positions.values() if p.status == "OPEN")
                    current_open_risk_usdc = sum(
                        (
                            compute_open_position_risk_usdc(
                                qty=p.qty,
                                mark_price=mark_prices_by_sym.get(open_sym, p.entry_price),
                                stop_price=p.stop_price,
                            )
                            for open_sym, p in positions.items()
                            if p.status == "OPEN"
                        ),
                        Decimal("0"),
                    )

                    effective_free_for_sizing = adjust_free_quote_for_entry_fee(
                        free_quote_usdc=free_usdc,
                        effective_equity_usdc=effective_equity,
                        fee_rate=fee_rate,
                        risk_cfg=config.risk,
                    )
                    sizing = calculate_position_size(
                        effective_equity_usdc=effective_equity,
                        free_quote_usdc=effective_free_for_sizing,
                        entry_price=book.best_ask,
                        stop_price=floored_stop,
                        market_rules=rules,
                        risk_cfg=config.risk,
                        open_position_count=open_count,
                        current_open_risk_usdc=current_open_risk_usdc,
                    )
                    if not sizing.approved:
                        actions_log.append({"action": sizing.reason, "symbol": sym})
                        continue

                    deployed_pct = (
                        ((recon.equity_usdc - free_usdc) / recon.equity_usdc) * Decimal("100")
                        if recon.equity_usdc > Decimal("0")
                        else Decimal("0")
                    )

                    news_res = news_fetcher.fetch_for_asset(rules.base_asset)
                    veto = veto_gate.evaluate(
                        candidate=cand,
                        notional_usdc=sizing.notional_usdc,
                        risk_usdc=sizing.risk_usdc,
                        portfolio_deployed_pct=deployed_pct,
                        open_position_count=open_count,
                        market_rules=rules,
                        base_health=currency_health.get(rules.base_asset.upper()),
                        quote_health=quote_health,
                        news_result=news_res,
                    )
                    decision_id = f"llm_{now.strftime('%Y%m%dT%H%M%SZ')}_{sym}_{uuid.uuid4().hex[:6]}"
                    store.save_llm_decision(
                        LlmDecisionDoc(
                            decision_id=decision_id,
                            strategy_name=strategy.name,
                            symbol=sym,
                            model_id=veto.model_id,
                            prompt_hash=veto.prompt_hash,
                            feed_status=veto.feed_status,
                            setup_json=veto.setup_json,
                            headlines=list(veto.headlines),
                            decision=veto.decision,
                            risk_flags=list(veto.risk_flags),
                            rationale=veto.rationale,
                            tokens_in=veto.tokens_in,
                            tokens_out=veto.tokens_out,
                            latency_ms=veto.latency_ms,
                        )
                    )

                    if not veto.approved:
                        actions_log.append(
                            {
                                "action": "LLM_VETO",
                                "symbol": sym,
                                "flags": list(veto.risk_flags),
                                "reason": veto.fail_closed_reason or veto.rationale,
                            }
                        )
                        alerts.append(
                            f"VETO {sym} ({', '.join(veto.risk_flags) or 'RISK'}): {veto.rationale}"
                        )
                        continue

                    limit_price = floor_to_scale(
                        book.best_ask * (Decimal("1") + config.execution.ioc_slippage_cap_pct),
                        rules.price_scale,
                    )
                    entry_cid = _client_order_id("ent", sym)
                    fill = adapter.place_ioc_limit_order(
                        sym, "BUY", sizing.quantity, limit_price, entry_cid
                    )
                    if fill.filled_qty <= Decimal("0"):
                        actions_log.append({"action": "IOC_UNFILLED", "symbol": sym})
                        alerts.append(f"IOC UNFILLED {sym}: limit={limit_price}")
                        continue

                    if fill.fee_currency.upper() == rules.base_asset.upper():
                        net_base = max(Decimal("0"), fill.filled_qty - fill.fee)
                        entry_fee_usdc = fill.fee * fill.avg_price
                        quote_spent = fill.filled_qty * fill.avg_price
                    else:
                        net_base = fill.filled_qty
                        entry_fee_usdc = fill.fee
                        quote_spent = (fill.filled_qty * fill.avg_price) + fill.fee

                    floored_qty = floor_to_scale(net_base, rules.quantity_scale)
                    filled_notional = floored_qty * fill.avg_price

                    if floored_qty > Decimal("0") and filled_notional >= rules.min_amount:
                        stop_order: StopOrder | None = None
                        stop_err = ""
                        stop_attempts = config.execution.smart_order_retries + 1
                        for attempt in range(stop_attempts):
                            try:
                                stop_cid = _client_order_id("stp", sym)
                                stop_order = adapter.create_stop_order(
                                    sym, "SELL", floored_qty, floored_stop, stop_cid
                                )
                                break
                            except Exception as exc:
                                stop_err = str(exc)
                                if attempt + 1 < stop_attempts:
                                    sleeper(config.execution.smart_order_retry_delay_seconds)

                        if stop_order is None:
                            # Persist HALTED_SOFT BEFORE emergency sell so failures never leave halted=False.
                            runtime = store.update_runtime_config(
                                runtime.revision,
                                halted=True,
                                halt_type="OPERATIONAL",
                                halt_reason=f"UNPROTECTED_POSITION_SMART_ORDER_FAILED:{sym}",
                            )
                            emergency_client_order_id = _client_order_id("emx", sym)
                            try:
                                emergency_fill = adapter.place_market_order(
                                    sym, "SELL", floored_qty, emergency_client_order_id
                                )
                                emergency_fee_usdc = _fee_in_quote(emergency_fill, quote)
                                emergency_pnl = (
                                    (emergency_fill.filled_qty * emergency_fill.avg_price) - emergency_fee_usdc
                                ) - ((fill.filled_qty * fill.avg_price) + entry_fee_usdc)
                                store.append_position_event(
                                    sym,
                                    PositionEventDoc(
                                        event_id=f"emx_{uuid.uuid4().hex[:12]}",
                                        event_type="EXIT_FLATTEN",
                                        strategy_name=strategy.name,
                                        exit_reason=f"SMART_ORDER_FAILED:{stop_err[:120]}",
                                        qty=emergency_fill.filled_qty,
                                        price=emergency_fill.avg_price,
                                        fee_usdc=emergency_fee_usdc,
                                        realized_pnl_usdc=emergency_pnl,
                                        smart_order_id="",
                                        client_order_id=emergency_client_order_id,
                                    ),
                                )
                                actions_log.append({"action": "SMART_ORDER_FAILED_FLATTEN", "symbol": sym})
                                alerts.append(
                                    f"CRITICAL: {sym} STOP Smart Order failed ({stop_err}); emergency MARKET exit executed and bot HALTED_SOFT."
                                )
                            except Exception as emergency_exc:
                                errors_log.append(f"Emergency MARKET sell failed for {sym}: {emergency_exc}")
                                actions_log.append({"action": "SMART_ORDER_AND_EMERGENCY_SELL_FAILED", "symbol": sym})
                                alerts.append(
                                    f"CRITICAL: {sym} STOP Smart Order failed ({stop_err}) AND emergency MARKET exit failed ({emergency_exc}); MANUAL INTERVENTION REQUIRED."
                                )
                            break

                        pos = positions[sym]
                        positions[sym] = store.upsert_position_and_event(
                            sym,
                            pos.revision,
                            status="OPEN",
                            strategy_name=strategy.name,
                            qty=floored_qty,
                            entry_price=fill.avg_price,
                            entry_fee_usdc=entry_fee_usdc,
                            entry_at=now,
                            smart_order_id=stop_order.smart_order_id,
                            stop_price=floored_stop,
                            initial_stop_price=floored_stop,
                            cooldown_until_candle_at=None,
                            event=PositionEventDoc(
                                event_id=f"ent_{uuid.uuid4().hex[:12]}",
                                event_type="ENTRY_OPENED",
                                strategy_name=strategy.name,
                                exit_reason="",
                                qty=floored_qty,
                                price=fill.avg_price,
                                fee_usdc=entry_fee_usdc,
                                realized_pnl_usdc=Decimal("0"),
                                smart_order_id=stop_order.smart_order_id,
                                client_order_id=entry_cid,
                            ),
                        )
                        free_usdc = max(Decimal("0"), free_usdc - quote_spent)
                        mark_prices_by_sym[sym] = fill.avg_price
                        actions_log.append(
                            {
                                "action": "ENTRY_OPENED",
                                "symbol": sym,
                                "qty": str(floored_qty),
                                "price": str(fill.avg_price),
                                "stop": str(floored_stop),
                            }
                        )
                        alerts.append(
                            f"ENTRY {sym}: bought {floored_qty} @ {fill.avg_price:.4f} | STOP @ {floored_stop:.4f}"
                        )
                    else:
                        store.append_position_event(
                            sym,
                            PositionEventDoc(
                                event_id=f"dust_{uuid.uuid4().hex[:12]}",
                                event_type="PARTIAL_FILL_DUST",
                                strategy_name=strategy.name,
                                exit_reason="PARTIAL_FILL_DUST",
                                qty=floored_qty,
                                price=fill.avg_price,
                                fee_usdc=entry_fee_usdc,
                                realized_pnl_usdc=Decimal("0"),
                                smart_order_id="",
                                client_order_id=entry_cid,
                            ),
                        )
                        free_usdc = max(Decimal("0"), free_usdc - quote_spent)
                        mark_prices_by_sym[sym] = fill.avg_price
                        actions_log.append(
                            {"action": "PARTIAL_FILL_DUST", "symbol": sym, "qty": str(floored_qty)}
                        )
                        alerts.append(
                            f"PARTIAL_FILL_DUST {sym}: filled {floored_qty} (< minAmount {rules.min_amount}); no position opened."
                        )

            if not errors_log:
                if free_usdc != recon.free_usdc or portfolio.consecutive_errors != 0:
                    portfolio = store.update_portfolio_state(
                        portfolio.revision,
                        free_usdc=free_usdc,
                        consecutive_errors=0,
                    )
            elif free_usdc != recon.free_usdc:
                portfolio = store.update_portfolio_state(
                    portfolio.revision,
                    free_usdc=free_usdc,
                )

            open_count = sum(1 for p in positions.values() if p.status == "OPEN")
            hb_hour = config.telegram.daily_heartbeat_utc_hour
            boundary_dt = ref_candle_close_dt + timedelta(seconds=1)
            is_heartbeat = hb_hour >= 0 and boundary_dt.hour == hb_hour and boundary_dt.minute == 0
            should_notify = bool(alerts or errors_log or is_heartbeat)
            notification_text = _format_cycle_notification(
                mode=runtime.mode,
                strategy_name=strategy.name,
                equity_usdc=recon.equity_usdc,
                free_usdc=free_usdc,
                hwm_usdc=recon.hwm_usdc,
                open_positions_count=open_count,
                alerts=alerts,
                errors=errors_log,
                is_heartbeat=is_heartbeat,
            )

        except Exception as exc:
            errors_log.append(str(exc))
            latest_snap = store.load_cycle_snapshot(watchlist)
            next_errs = latest_snap.portfolio.consecutive_errors + 1
            store.update_portfolio_state(latest_snap.portfolio.revision, consecutive_errors=next_errs)
            cb = evaluate_circuit_breakers(
                equity_usdc=latest_snap.portfolio.equity_usdc,
                daily_baseline_usdc=latest_snap.portfolio.daily_baseline_usdc,
                hwm_usdc=latest_snap.portfolio.hwm_usdc,
                consecutive_errors=next_errs,
                risk_cfg=config.risk,
            )
            if cb.halted and not latest_snap.runtime.halted:
                store.update_runtime_config(
                    latest_snap.runtime.revision,
                    halted=True,
                    halt_type=cb.halt_type,
                    halt_reason=cb.halt_reason,
                )
                alerts.append(f"HALTED_SOFT ({cb.halt_type}): {cb.halt_reason}")
            open_count = sum(1 for p in latest_snap.positions.values() if p.status == "OPEN")
            is_heartbeat = False
            should_notify = True
            notification_text = _format_cycle_notification(
                mode=latest_snap.runtime.mode,
                strategy_name=strategy.name,
                equity_usdc=latest_snap.portfolio.equity_usdc,
                free_usdc=latest_snap.portfolio.free_usdc,
                hwm_usdc=latest_snap.portfolio.hwm_usdc,
                open_positions_count=open_count,
                alerts=alerts,
                errors=errors_log,
                is_heartbeat=False,
            )

        duration_ms = max(0, int((perf_counter() - start_perf) * 1000))
        store.save_cycle(
            CycleRecordDoc(
                cycle_id=cycle_id,
                strategy_name=strategy.name,
                candle_close_at=ref_candle_close_dt,
                equity_usdc=equity_for_record,
                signals=signals_log,
                actions=actions_log,
                errors=errors_log,
                duration_ms=duration_ms,
            )
        )

        if should_notify and notifier is not None:
            notifier(notification_text)

        return CycleExecutionResult(
            cycle_id=cycle_id,
            strategy_name=strategy.name,
            equity_usdc=equity_for_record,
            signals=tuple(signals_log),
            actions=tuple(actions_log),
            errors=tuple(errors_log),
            alerts=tuple(alerts),
            should_notify=should_notify,
            is_heartbeat=is_heartbeat,
            notification_text=notification_text,
        )
    finally:
        store.release_lock(holder_id, lock.revision)


def execute_flatten(
    *,
    config: AgentConfig,
    adapter: ExchangeAdapter,
    store: FirestoreStore,
    snapshot: CycleSnapshot | None = None,
) -> FlattenResult:
    """Emergency liquidation: cancel all Smart/limit orders, market-sell open positions, soft-halt."""
    watchlist = config.exchange.watchlist
    quote = config.exchange.quote_currency.upper()
    active_snapshot = snapshot if snapshot is not None else store.load_cycle_snapshot(watchlist)
    market_rules = adapter.get_market_rules(watchlist)

    adapter.cancel_all_stop_orders(watchlist)
    adapter.cancel_all_open_orders(watchlist)
    balances = adapter.get_balances()

    liquidated: list[str] = []
    errors: list[str] = []

    for sym in watchlist:
        rules = market_rules[sym]
        pos = active_snapshot.positions[sym]
        bal = balances.get(rules.base_asset.upper())
        avail_qty = floor_to_scale(bal.total if bal else Decimal("0"), rules.quantity_scale)

        try:
            book = adapter.get_orderbook_top(sym)
            if avail_qty > Decimal("0") and (avail_qty * book.best_bid) >= rules.min_amount:
                cid = _client_order_id("flt", sym)
                fill = adapter.place_market_order(sym, "SELL", avail_qty, cid)
                fee_usdc = _fee_in_quote(fill, quote)
                net_proceeds = (fill.filled_qty * fill.avg_price) - fee_usdc
                cost_basis = (pos.qty * pos.entry_price) + pos.entry_fee_usdc
                pnl = net_proceeds - cost_basis if pos.status == "OPEN" else Decimal("0")
                ev = PositionEventDoc(
                    event_id=f"flt_{uuid.uuid4().hex[:12]}",
                    event_type="EXIT_FLATTEN",
                    strategy_name=pos.strategy_name or config.strategy.active_strategy,
                    exit_reason="OPERATOR_FLATTEN",
                    qty=fill.filled_qty,
                    price=fill.avg_price,
                    fee_usdc=fee_usdc,
                    realized_pnl_usdc=pnl,
                    smart_order_id=pos.smart_order_id,
                    client_order_id=cid,
                )
                if pos.status == "OPEN":
                    store.upsert_position_and_event(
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
                        cooldown_until_candle_at=pos.cooldown_until_candle_at,
                        event=ev,
                    )
                else:
                    store.append_position_event(sym, ev)
                liquidated.append(f"{sym}: {fill.filled_qty} @ {fill.avg_price:.4f}")
            elif pos.status == "OPEN":
                store.upsert_position_and_event(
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
                    cooldown_until_candle_at=pos.cooldown_until_candle_at,
                    event=PositionEventDoc(
                        event_id=f"flt_{uuid.uuid4().hex[:12]}",
                        event_type="EXIT_FLATTEN",
                        strategy_name=pos.strategy_name or config.strategy.active_strategy,
                        exit_reason="OPERATOR_FLATTEN_ZERO_BAL",
                        qty=Decimal("0"),
                        price=Decimal("0"),
                        fee_usdc=Decimal("0"),
                        realized_pnl_usdc=Decimal("0"),
                        smart_order_id=pos.smart_order_id,
                        client_order_id="",
                    ),
                )
        except Exception as exc:
            errors.append(f"{sym}: {exc}")

    runtime = active_snapshot.runtime
    if not runtime.halted or runtime.halt_reason != "OPERATOR_FLATTEN":
        store.update_runtime_config(
            runtime.revision,
            halted=True,
            halt_type="OPERATIONAL",
            halt_reason="OPERATOR_FLATTEN",
        )

    lines = ["FLATTEN EXECUTED (HALTED_SOFT)"]
    if liquidated:
        lines.append("Liquidated:")
        lines.extend(f"- {item}" for item in liquidated)
    else:
        lines.append("No watchlist positions >= minAmount to liquidate.")
    if errors:
        lines.append("Errors:")
        lines.extend(f"- {err}" for err in errors)

    return FlattenResult(
        liquidated_symbols=tuple(liquidated),
        errors=tuple(errors),
        summary_text="\n".join(lines),
    )
