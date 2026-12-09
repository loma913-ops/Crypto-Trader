"""Unit tests verifying backtest accuracy, next-bar-open fills, liquidation fees, and zero pagination gaps."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from backtest.fetch_candles import count_candle_gaps, fetch_symbol_history_from_trades
from backtest.run_backtest import (
    SimulatedTrade,
    apply_cli_overrides,
    build_simulation_context,
    compute_annualized_sharpe,
    compute_trade_bootstrap_p_value,
    evaluate_regime_breakdown,
    format_trades_report,
    prepare_strategy_cache,
    run_simulation,
)
import pytest
from adapters.base import Candle, MarketRules, TradeTick
from config import load_config
from core.strategies.base import EntryCandidate, ExitSignal, RatchetSignal


class _StubAdapter:
    """Stub adapter returning synthetic ascending trade ticks across pages."""

    def __init__(self, all_ticks: list[TradeTick], page_size: int = 25) -> None:
        self._ticks = all_ticks
        self._page_size = page_size

    def get_trades_page(
        self,
        symbol: str,
        *,
        since_ns: str | None = None,
    ) -> tuple[list[TradeTick], str]:
        since_ms = int(since_ns) // 1_000_000 if since_ns is not None else 0
        eligible = [t for t in self._ticks if t.time_ms >= since_ms]
        page = eligible[: self._page_size]
        if not page:
            return [], since_ns or "0"
        next_ns = str((page[-1].time_ms + 1) * 1_000_000)
        return page, next_ns


class _OneShotStrategy:
    """Deterministic test strategy emitting one entry on bar 1 and no exits."""

    def __init__(self, common_cfg: Any, stop_price: Decimal) -> None:
        self._common = common_cfg
        self._stop_price = stop_price

    @property
    def name(self) -> str:
        return "one_shot"

    @property
    def warmup_bars(self) -> int:
        return 1

    @property
    def common_config(self) -> Any:
        return self._common

    def prepare(self, candles: Sequence[Candle]) -> None:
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
        if bar_index == 1 and not has_open_position:
            return EntryCandidate(
                symbol=symbol,
                strategy_name=self.name,
                close=candles[bar_index].close,
                atr_value=Decimal("2"),
                breakout_score=Decimal("1"),
                initial_stop_price=self._stop_price,
            )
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
    ) -> ExitSignal | RatchetSignal | None:
        return None

    def is_regime_bullish(
        self,
        *,
        candles: Sequence[Candle],
        bar_index: int,
        prepared: Any,
    ) -> bool:
        return True

    def stop_atr_at(self, prepared: Any, bar_index: int) -> Decimal | None:
        return Decimal("2")


def _c(idx: int, o: str, h: str, l: str, c: str, step: int = 3_600_000) -> Candle:
    return Candle(
        open_time_ms=idx * step,
        close_time_ms=(idx + 1) * step - 1,
        open=Decimal(o),
        high=Decimal(h),
        low=Decimal(l),
        close=Decimal(c),
        volume=Decimal("10"),
        quote_volume=Decimal("1000"),
    )


def test_fetch_symbol_history_has_zero_pagination_gaps() -> None:
    step_ms = 3_600_000
    ticks = [
        TradeTick(Decimal("100"), Decimal("10"), i * step_ms + 1000, "b")
        for i in range(120)
    ]
    adapter = _StubAdapter(ticks, page_size=25)
    by_iv = fetch_symbol_history_from_trades(
        adapter=adapter,  # type: ignore[arg-type]
        symbol="BTC_USDC",
        interval_windows={"HOUR_1": (3600, 0, 120 * step_ms)},
    )
    fetched = by_iv["HOUR_1"]
    assert len(fetched) == 120
    assert count_candle_gaps(fetched, 3600) == 0


def test_next_bar_open_fill_and_same_bar_whipsaw_stop() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDC",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(cfg.backtest, taker_fee_pct=Decimal("0.002"), slippage_pct=Decimal("0.002")),
    )
    rules = {
        "BTC_USDC": MarketRules(
            symbol="BTC_USDC",
            base_asset="BTC",
            quote_asset="USDC",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    # Bar 1 closes at 100 (signal fires). Bar 2 opens at 110 (entry MUST fill at 110 * 1.002, not 100),
    # then drops intrabar to low=90 hitting stop=95 on the same bar!
    candles = {
        "BTC_USDC": [
            _c(0, "100", "101", "99", "100"),
            _c(1, "100", "101", "99", "100"),
            _c(2, "110", "111", "90", "105"),
            _c(3, "105", "106", "104", "105"),
        ]
    }
    strat = _OneShotStrategy(cfg.strategy.common, stop_price=Decimal("95"))
    res = run_simulation(
        config=cfg,
        strategy=strat,
        candles_by_symbol=candles,
        market_rules=rules,
        initial_capital_usdc=Decimal("400"),
    )
    assert res.trade_count == 1
    assert res.closed_pnl_usdc < Decimal("0")
    assert res.open_positions_at_end == 0
    assert len(res.trades) == 1
    assert res.trades[0].entry_time_ms == 2 * 3_600_000
    assert res.trades[0].exit_time_ms == 2 * 3_600_000
    assert res.trades[0].exit_reason == "STOP_TRIGGERED"
    assert res.trades[0].entry_fee_usdc > Decimal("0")
    assert res.trades[0].exit_fee_usdc > Decimal("0")


def test_end_of_window_deducts_liquidation_fee_and_slippage() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDC",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(cfg.backtest, taker_fee_pct=Decimal("0.01"), slippage_pct=Decimal("0.01")),
    )
    rules = {
        "BTC_USDC": MarketRules(
            symbol="BTC_USDC",
            base_asset="BTC",
            quote_asset="USDC",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    # Flat 100 price throughout: entry at bar 2 open=100, still open at bar 2 close=100.
    # Final net-liquidation equity must reflect BOTH entry and exit fees + slippage (< 400).
    candles = {
        "BTC_USDC": [
            _c(0, "100", "100", "100", "100"),
            _c(1, "100", "100", "100", "100"),
            _c(2, "100", "100", "100", "100"),
        ]
    }
    strat = _OneShotStrategy(cfg.strategy.common, stop_price=Decimal("90"))
    res = run_simulation(
        config=cfg,
        strategy=strat,
        candles_by_symbol=candles,
        market_rules=rules,
        initial_capital_usdc=Decimal("400"),
    )
    assert res.open_positions_at_end == 1
    assert len(res.open_positions) == 1
    assert res.open_positions[0].entry_time_ms == 2 * 3_600_000
    # Round-trip 1% fee + 1% slip each way (~4% on deployed capital) -> strictly below 400
    assert res.final_equity_usdc < Decimal("399")


def test_zero_trade_simulation_returns_zero_profit_factor() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDC",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
    )
    rules = {
        "BTC_USDC": MarketRules(
            symbol="BTC_USDC",
            base_asset="BTC",
            quote_asset="USDC",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    candles = {"BTC_USDC": [_c(i, "100", "100", "100", "100") for i in range(4)]}
    strat = _OneShotStrategy(cfg.strategy.common, stop_price=Decimal("200"))  # invalid stop -> 0 trades
    res = run_simulation(
        config=cfg,
        strategy=strat,
        candles_by_symbol=candles,
        market_rules=rules,
        initial_capital_usdc=Decimal("400"),
    )
    assert res.trade_count == 0
    assert res.profit_factor == Decimal("0")


def test_format_trades_report_includes_closed_and_open_trades(tmp_path: Path) -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDC",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(
            cfg.backtest,
            taker_fee_pct=Decimal("0.002"),
            slippage_pct=Decimal("0.002"),
            trades_report_path=str(tmp_path / "trades.md"),
        ),
    )
    rules = {
        "BTC_USDC": MarketRules(
            symbol="BTC_USDC",
            base_asset="BTC",
            quote_asset="USDC",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    candles = {
        "BTC_USDC": [
            _c(0, "100", "101", "99", "100"),
            _c(1, "100", "101", "99", "100"),
            _c(2, "110", "111", "90", "105"),
            _c(3, "105", "106", "104", "105"),
        ]
    }
    strat = _OneShotStrategy(cfg.strategy.common, stop_price=Decimal("95"))
    res = run_simulation(
        config=cfg,
        strategy=strat,
        candles_by_symbol=candles,
        market_rules=rules,
        initial_capital_usdc=Decimal("400"),
    )
    md = format_trades_report(
        cfg=cfg,
        summary=res,
        market_rules=rules,
        start_dt="1970-01-01 01:00 UTC",
        end_dt="1970-01-01 03:00 UTC",
        generated_at="2026-12-08 12:00 UTC",
    )
    assert "# Backtest Buy/Sell Trade Log" in md
    assert "## 1. Per-Symbol Summary" in md
    assert "| `BTC_USDC` | 1 | 0.0% |" in md
    assert "| **Total** | **1** | **0.0%** | N/A |" in md
    assert "## 2. Closed Buy/Sell Trades" in md
    assert "| 1 | `BTC_USDC` | 1970-01-01 02:00 |" in md
    assert "`STOP_TRIGGERED`" in md
    assert "## 3. Open Positions at End of Window" in md


def test_sharpe_bootstrap_cli_overrides_and_regime_breakdown() -> None:
    # Flat equity -> 0 Sharpe
    flat_points = [(d, Decimal("400")) for d in range(1, 10)]
    assert compute_annualized_sharpe(flat_points, 365, Decimal("0")) == Decimal("0")

    # Steady positive growth with slight variance -> positive Sharpe
    up_points = [
        (d, Decimal("400") + Decimal(d * 2) + (Decimal("1") if d % 2 == 0 else Decimal("0")))
        for d in range(1, 15)
    ]
    sharpe_daily = compute_annualized_sharpe(up_points, 365, Decimal("0"))
    assert sharpe_daily > Decimal("1")

    # 3-day steps over the same percentage changes should scale by 1/sqrt(3)
    tri_points = [(d * 3, eq) for d, eq in up_points]
    sharpe_3d = compute_annualized_sharpe(tri_points, 365, Decimal("0"))
    assert Decimal("0") < sharpe_3d < sharpe_daily

    # Bootstrap p-value
    def _trade(ret_pct: str) -> SimulatedTrade:
        return SimulatedTrade(
            symbol="BTC_USDC",
            qty=Decimal("1"),
            entry_price=Decimal("100"),
            exit_price=Decimal("105"),
            net_pnl_usdc=Decimal(ret_pct),
            return_pct=Decimal(ret_pct),
            exit_reason="TEST",
            bars_held=1,
            entry_time_ms=0,
            exit_time_ms=3600_000,
            entry_fee_usdc=Decimal("0"),
            exit_fee_usdc=Decimal("0"),
        )

    assert compute_trade_bootstrap_p_value([_trade("5")], 200, 42) is None
    assert compute_trade_bootstrap_p_value([_trade("4"), _trade("6"), _trade("3")], 200, 42) == Decimal("0.0000")
    mixed_p = compute_trade_bootstrap_p_value(
        [_trade("2"), _trade("-2"), _trade("2"), _trade("-2")], 500, 42
    )
    assert mixed_p is not None and mixed_p > Decimal("0.20")

    # CLI overrides & leader_regime_symbol validation
    cfg = load_config()
    over = apply_cli_overrides(cfg, candles_dir="data/candles_research", watchlist_csv="BTC_USDC,ETH_USDC")
    assert over.backtest.candles_dir == "data/candles_research"
    assert over.exchange.watchlist == ("BTC_USDC", "ETH_USDC")
    with pytest.raises(ValueError, match="leader_regime_enabled"):
        apply_cli_overrides(cfg, watchlist_csv="ETH_USDC,SOL_USDC")

    # Regime breakdown classifies BULL (> +20%) and BEAR (< -20%) segments cleanly
    cfg_seg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDC",), candle_interval="DAY_1", candle_interval_seconds=86400),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(
            cfg.backtest,
            regimes=replace(cfg.backtest.regimes, segment_days=10),
        ),
    )
    rules = {
        "BTC_USDC": MarketRules(
            symbol="BTC_USDC",
            base_asset="BTC",
            quote_asset="USDC",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    # 22 daily bars: bars 0..1 unused warmup, bars 2..11 rally 100 -> 150 (+50% BULL), bars 12..21 drop 150 -> 90 (-40% BEAR)
    day_candles: list[Candle] = []
    for i in range(22):
        px = Decimal("100") if i <= 2 else (
            Decimal("100") + Decimal(i - 2) * Decimal("5")
            if i < 12
            else Decimal("150") - Decimal(i - 11) * Decimal("6")
        )
        day_candles.append(
            Candle(
                open_time_ms=i * 86_400_000,
                close_time_ms=(i + 1) * 86_400_000 - 1,
                open=px,
                high=px + Decimal("2"),
                low=px - Decimal("2"),
                close=px,
                volume=Decimal("100"),
                quote_volume=Decimal("10000"),
            )
        )
    strat = _OneShotStrategy(cfg_seg.strategy.common, stop_price=Decimal("50"))
    segs, aggs = evaluate_regime_breakdown(
        cfg=cfg_seg,
        strategy=strat,
        candles_by_symbol={"BTC_USDC": day_candles},
        market_rules=rules,
        common_ts=[c.open_time_ms for c in day_candles],
        aligned_start_bar=1,
    )
    assert [s.regime for s in segs] == ["BULL", "BEAR"]
    assert {a.regime for a in aggs} == {"BULL", "BEAR"}

    # Cached SimulationContext + PreparedStrategyCache matches uncached run_simulation bit-for-bit
    sim_ctx = build_simulation_context(config=cfg_seg, candles_by_symbol={"BTC_USDC": day_candles})
    prep_cache = prepare_strategy_cache(
        config=cfg_seg,
        strategy=strat,
        candles_by_symbol={"BTC_USDC": day_candles},
        regime_candles_by_symbol=None,
        sim_context=sim_ctx,
    )
    uncached = run_simulation(
        config=cfg_seg,
        strategy=strat,
        candles_by_symbol={"BTC_USDC": day_candles},
        market_rules=rules,
        initial_capital_usdc=cfg_seg.backtest.initial_capital_usdc,
    )
    cached = run_simulation(
        config=cfg_seg,
        strategy=strat,
        candles_by_symbol={"BTC_USDC": day_candles},
        market_rules=rules,
        initial_capital_usdc=cfg_seg.backtest.initial_capital_usdc,
        sim_context=sim_ctx,
        prepared_cache=prep_cache,
    )
    assert cached == uncached
