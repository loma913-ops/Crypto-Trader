"""Pure-Python Decimal position sizing, precision rounding, and circuit breakers."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN

from adapters.base import MarketRules
from config import RiskConfig


@dataclass(frozen=True)
class PositionSizingResult:
    """Outcome of volatility-adjusted position sizing and exchange minAmount checks."""

    approved: bool
    reason: str
    quantity: Decimal
    notional_usdt: Decimal
    risk_usdt: Decimal


@dataclass(frozen=True)
class CircuitBreakerStatus:
    """Evaluation of daily loss, peak drawdown, and error-count circuit breakers."""

    halted: bool
    halt_type: str
    halt_reason: str
    daily_loss_pct: Decimal
    drawdown_pct: Decimal


def floor_to_scale(value: Decimal, scale: int) -> Decimal:
    """Floor a Decimal value down to `scale` decimal places."""
    if scale < 0:
        raise ValueError(f"Scale must be >= 0, got {scale}")
    quantum = Decimal("1") / (Decimal("10") ** scale)
    return value.quantize(quantum, rounding=ROUND_DOWN)


def adjust_free_quote_for_entry_fee(
    *,
    free_quote_usdt: Decimal,
    effective_equity_usdt: Decimal,
    fee_rate: Decimal,
    risk_cfg: RiskConfig,
) -> Decimal:
    """Deduct estimated entry taker fee from deployable quote above the configured reserve."""
    min_reserve_usdt = effective_equity_usdt * risk_cfg.min_quote_reserve_pct
    return free_quote_usdt - (
        max(Decimal("0"), free_quote_usdt - min_reserve_usdt)
        * (fee_rate / (Decimal("1") + fee_rate))
    )


def compute_open_position_risk_usdt(
    *,
    qty: Decimal,
    mark_price: Decimal,
    stop_price: Decimal,
) -> Decimal:
    """Compute current mark-to-market stop risk in quote currency for an open position."""
    if qty <= Decimal("0") or mark_price <= stop_price:
        return Decimal("0")
    return qty * (mark_price - stop_price)


def calculate_position_size(
    *,
    effective_equity_usdt: Decimal,
    free_quote_usdt: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    market_rules: MarketRules,
    risk_cfg: RiskConfig,
    open_position_count: int = 0,
    current_open_risk_usdt: Decimal = Decimal("0"),
) -> PositionSizingResult:
    """Compute risk- and cap-constrained spot quantity in pure Decimal."""
    stop_distance = entry_price - stop_price
    if entry_price <= Decimal("0") or stop_distance <= Decimal("0"):
        return PositionSizingResult(
            approved=False,
            reason="INVALID_STOP_DISTANCE",
            quantity=Decimal("0"),
            notional_usdt=Decimal("0"),
            risk_usdt=Decimal("0"),
        )

    if effective_equity_usdt <= Decimal("0"):
        return PositionSizingResult(
            approved=False,
            reason="ZERO_EQUITY",
            quantity=Decimal("0"),
            notional_usdt=Decimal("0"),
            risk_usdt=Decimal("0"),
        )

    if open_position_count >= risk_cfg.max_open_positions:
        return PositionSizingResult(
            approved=False,
            reason="MAX_OPEN_POSITIONS_REACHED",
            quantity=Decimal("0"),
            notional_usdt=Decimal("0"),
            risk_usdt=Decimal("0"),
        )

    max_open_risk_usdt = effective_equity_usdt * risk_cfg.max_total_open_risk_pct
    remaining_risk_budget = max(
        Decimal("0"),
        max_open_risk_usdt - max(Decimal("0"), current_open_risk_usdt),
    )
    if remaining_risk_budget <= Decimal("0"):
        return PositionSizingResult(
            approved=False,
            reason="MAX_OPEN_RISK_REACHED",
            quantity=Decimal("0"),
            notional_usdt=Decimal("0"),
            risk_usdt=Decimal("0"),
        )

    q_risk = (effective_equity_usdt * risk_cfg.risk_per_trade_pct) / stop_distance
    q_portfolio_risk = remaining_risk_budget / stop_distance
    q_cap = (effective_equity_usdt * risk_cfg.max_asset_notional_pct) / entry_price

    min_reserve = effective_equity_usdt * risk_cfg.min_quote_reserve_pct
    deployable_quote = max(Decimal("0"), free_quote_usdt - min_reserve)
    q_avail = deployable_quote / entry_price

    raw_qty = min(q_risk, q_portfolio_risk, q_cap, q_avail)
    floored_qty = floor_to_scale(raw_qty, market_rules.quantity_scale)
    notional = floored_qty * entry_price
    risk_usdt = floored_qty * stop_distance

    if deployable_quote <= Decimal("0") or floored_qty <= Decimal("0"):
        reason = "INSUFFICIENT_RESERVE" if deployable_quote <= Decimal("0") else "SKIPPED_BELOW_MIN_NOTIONAL"
        return PositionSizingResult(
            approved=False,
            reason=reason,
            quantity=Decimal("0"),
            notional_usdt=Decimal("0"),
            risk_usdt=Decimal("0"),
        )

    required_min_notional = market_rules.min_amount * risk_cfg.min_notional_buffer_multiplier
    if floored_qty < market_rules.min_quantity or notional < required_min_notional:
        return PositionSizingResult(
            approved=False,
            reason="SKIPPED_BELOW_MIN_NOTIONAL",
            quantity=floored_qty,
            notional_usdt=notional,
            risk_usdt=risk_usdt,
        )

    return PositionSizingResult(
        approved=True,
        reason="OK",
        quantity=floored_qty,
        notional_usdt=notional,
        risk_usdt=risk_usdt,
    )


def evaluate_circuit_breakers(
    *,
    equity_usdt: Decimal,
    daily_baseline_usdt: Decimal,
    hwm_usdt: Decimal,
    consecutive_errors: int,
    risk_cfg: RiskConfig,
) -> CircuitBreakerStatus:
    """Evaluate portfolio drawdown, daily loss, and consecutive error halts."""
    daily_loss_pct = Decimal("0")
    if daily_baseline_usdt > Decimal("0"):
        daily_loss_pct = max(Decimal("0"), (daily_baseline_usdt - equity_usdt) / daily_baseline_usdt)

    drawdown_pct = Decimal("0")
    if hwm_usdt > Decimal("0"):
        drawdown_pct = max(Decimal("0"), (hwm_usdt - equity_usdt) / hwm_usdt)

    if daily_loss_pct > risk_cfg.daily_loss_halt_pct:
        return CircuitBreakerStatus(
            halted=True,
            halt_type="FINANCIAL",
            halt_reason=f"Daily loss {daily_loss_pct:.4f} exceeded {risk_cfg.daily_loss_halt_pct:.4f}",
            daily_loss_pct=daily_loss_pct,
            drawdown_pct=drawdown_pct,
        )

    if drawdown_pct > risk_cfg.max_drawdown_halt_pct:
        return CircuitBreakerStatus(
            halted=True,
            halt_type="FINANCIAL",
            halt_reason=f"Max drawdown {drawdown_pct:.4f} exceeded {risk_cfg.max_drawdown_halt_pct:.4f}",
            daily_loss_pct=daily_loss_pct,
            drawdown_pct=drawdown_pct,
        )

    if consecutive_errors >= risk_cfg.max_consecutive_errors:
        return CircuitBreakerStatus(
            halted=True,
            halt_type="OPERATIONAL",
            halt_reason=f"Consecutive errors {consecutive_errors} reached {risk_cfg.max_consecutive_errors}",
            daily_loss_pct=daily_loss_pct,
            drawdown_pct=drawdown_pct,
        )

    return CircuitBreakerStatus(
        halted=False,
        halt_type="NONE",
        halt_reason="",
        daily_loss_pct=daily_loss_pct,
        drawdown_pct=drawdown_pct,
    )
