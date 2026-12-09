"""Unit tests for Decimal position sizing, precision flooring, and circuit breakers."""

from decimal import Decimal

from adapters.base import MarketRules
from config import RiskConfig
from core.risk import (
    calculate_position_size,
    compute_open_position_risk_usdt,
    evaluate_circuit_breakers,
    floor_to_scale,
)


def _risk_cfg() -> RiskConfig:
    return RiskConfig(
        risk_per_trade_pct=Decimal("0.015"),
        max_asset_notional_pct=Decimal("0.30"),
        min_quote_reserve_pct=Decimal("0.15"),
        min_notional_buffer_multiplier=Decimal("1.05"),
        max_open_positions=3,
        max_total_open_risk_pct=Decimal("0.025"),
        daily_loss_halt_pct=Decimal("0.05"),
        max_drawdown_halt_pct=Decimal("0.15"),
        max_consecutive_errors=3,
    )


def _btc_rules() -> MarketRules:
    return MarketRules(
        symbol="BTC_USDT",
        base_asset="BTC",
        quote_asset="USDT",
        price_scale=2,
        quantity_scale=6,
        min_amount=Decimal("1"),
        min_quantity=Decimal("0.00001"),
        state="NORMAL",
    )


def test_floor_to_scale_rounds_down() -> None:
    assert floor_to_scale(Decimal("1.23999"), 2) == Decimal("1.23")
    assert floor_to_scale(Decimal("0.0019999"), 6) == Decimal("0.001999")


def test_position_sizing_caps_and_min_notional() -> None:
    cfg = _risk_cfg()
    rules = _btc_rules()

    res = calculate_position_size(
        effective_equity_usdt=Decimal("400"),
        free_quote_usdt=Decimal("400"),
        entry_price=Decimal("100000"),
        stop_price=Decimal("95000"),
        market_rules=rules,
        risk_cfg=cfg,
    )
    assert res.approved is True
    # Risk cap: (400 * 0.015) / 5000 = 0.001200 BTC ($120 <= 30% of $400)
    assert res.quantity == Decimal("0.001200")

    # Tiny equity where floored qty falls below min_amount * 1.05
    tiny_rules = MarketRules(
        symbol="ETH_USDT",
        base_asset="ETH",
        quote_asset="USDT",
        price_scale=2,
        quantity_scale=4,
        min_amount=Decimal("10"),
        min_quantity=Decimal("0.001"),
        state="NORMAL",
    )
    skipped = calculate_position_size(
        effective_equity_usdt=Decimal("30"),
        free_quote_usdt=Decimal("30"),
        entry_price=Decimal("3000"),
        stop_price=Decimal("2850"),
        market_rules=tiny_rules,
        risk_cfg=cfg,
    )
    assert skipped.approved is False
    assert skipped.reason == "SKIPPED_BELOW_MIN_NOTIONAL"


def test_circuit_breakers() -> None:
    cfg = _risk_cfg()

    healthy = evaluate_circuit_breakers(
        equity_usdt=Decimal("390"),
        daily_baseline_usdt=Decimal("400"),
        hwm_usdt=Decimal("410"),
        consecutive_errors=0,
        risk_cfg=cfg,
    )
    assert healthy.halted is False

    daily_halt = evaluate_circuit_breakers(
        equity_usdt=Decimal("379"),
        daily_baseline_usdt=Decimal("400"),
        hwm_usdt=Decimal("400"),
        consecutive_errors=0,
        risk_cfg=cfg,
    )
    assert daily_halt.halted is True
    assert daily_halt.halt_type == "FINANCIAL"

    dd_halt = evaluate_circuit_breakers(
        equity_usdt=Decimal("339"),
        daily_baseline_usdt=Decimal("350"),
        hwm_usdt=Decimal("400"),
        consecutive_errors=0,
        risk_cfg=cfg,
    )
    assert dd_halt.halted is True
    assert dd_halt.halt_type == "FINANCIAL"

    op_halt = evaluate_circuit_breakers(
        equity_usdt=Decimal("400"),
        daily_baseline_usdt=Decimal("400"),
        hwm_usdt=Decimal("400"),
        consecutive_errors=3,
        risk_cfg=cfg,
    )
    assert op_halt.halted is True
    assert op_halt.halt_type == "OPERATIONAL"


def test_open_position_risk_and_portfolio_caps() -> None:
    cfg = _risk_cfg()
    rules = _btc_rules()

    assert compute_open_position_risk_usdt(
        qty=Decimal("0.01"), mark_price=Decimal("10000"), stop_price=Decimal("9500")
    ) == Decimal("5.00")
    assert compute_open_position_risk_usdt(
        qty=Decimal("0.01"), mark_price=Decimal("9500"), stop_price=Decimal("9600")
    ) == Decimal("0")

    # Max concurrent positions cap blocks 4th position
    max_pos_res = calculate_position_size(
        effective_equity_usdt=Decimal("400"),
        free_quote_usdt=Decimal("400"),
        entry_price=Decimal("100000"),
        stop_price=Decimal("95000"),
        market_rules=rules,
        risk_cfg=cfg,
        open_position_count=3,
        current_open_risk_usdt=Decimal("0"),
    )
    assert max_pos_res.approved is False
    assert max_pos_res.reason == "MAX_OPEN_POSITIONS_REACHED"

    # Max total open risk (2.5% of $400 = $10.00) exhausted
    max_risk_res = calculate_position_size(
        effective_equity_usdt=Decimal("400"),
        free_quote_usdt=Decimal("400"),
        entry_price=Decimal("100000"),
        stop_price=Decimal("95000"),
        market_rules=rules,
        risk_cfg=cfg,
        open_position_count=2,
        current_open_risk_usdt=Decimal("10.00"),
    )
    assert max_risk_res.approved is False
    assert max_risk_res.reason == "MAX_OPEN_RISK_REACHED"

    # Partial open risk remaining ($8.00 used out of $10.00 budget -> $2.00 remaining, < $6.00 per-trade cap)
    scaled_res = calculate_position_size(
        effective_equity_usdt=Decimal("400"),
        free_quote_usdt=Decimal("400"),
        entry_price=Decimal("100000"),
        stop_price=Decimal("95000"),
        market_rules=rules,
        risk_cfg=cfg,
        open_position_count=2,
        current_open_risk_usdt=Decimal("8.00"),
    )
    assert scaled_res.approved is True
    # $2.00 / $5000 stop distance = 0.000400 BTC
    assert scaled_res.quantity == Decimal("0.000400")
    assert scaled_res.risk_usdt == Decimal("2.00")
