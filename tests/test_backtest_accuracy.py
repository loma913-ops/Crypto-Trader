"""Unit tests verifying backtest accuracy, next-bar-open fills, liquidation fees, and zero pagination gaps."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from backtest.fetch_candles import count_candle_gaps, fetch_symbol_history
from backtest.run_backtest import format_trades_report, run_simulation
from adapters.base import Candle, MarketRules
from config import load_config
from core.strategies.base import EntryCandidate, ExitSignal, RatchetSignal


class _StubAdapter:
    """Stub adapter returning synthetic contiguous candles across pages."""

    def __init__(self, all_candles: list[Candle]) -> None:
        self._candles = all_candles

    def get_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> list[Candle]:
        out = [
            c
            for c in self._candles
            if (start_time_ms is None or c.open_time_ms >= start_time_ms)
            and (end_time_ms is None or c.open_time_ms < end_time_ms)
        ]
        return out[:limit]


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
    full_series = [_c(i, "100", "101", "99", "100", step=step_ms) for i in range(120)]
    adapter = _StubAdapter(full_series)
    fetched = fetch_symbol_history(
        adapter=adapter,  # type: ignore[arg-type]
        symbol="BTC_USDT",
        interval="HOUR_1",
        interval_seconds=3600,
        candles_per_page=25,
        start_time_ms=0,
        end_time_ms=120 * step_ms,
    )
    assert len(fetched) == 120
    assert count_candle_gaps(fetched, 3600) == 0


def test_next_bar_open_fill_and_same_bar_whipsaw_stop() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(cfg.backtest, taker_fee_pct=Decimal("0.002"), slippage_pct=Decimal("0.002")),
    )
    rules = {
        "BTC_USDT": MarketRules(
            symbol="BTC_USDT",
            base_asset="BTC",
            quote_asset="USDT",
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
        "BTC_USDT": [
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
        initial_capital_usdt=Decimal("400"),
    )
    assert res.trade_count == 1
    assert res.closed_pnl_usdt < Decimal("0")
    assert res.open_positions_at_end == 0
    assert len(res.trades) == 1
    assert res.trades[0].entry_time_ms == 2 * 3_600_000
    assert res.trades[0].exit_time_ms == 2 * 3_600_000
    assert res.trades[0].exit_reason == "STOP_TRIGGERED"
    assert res.trades[0].entry_fee_usdt > Decimal("0")
    assert res.trades[0].exit_fee_usdt > Decimal("0")


def test_end_of_window_deducts_liquidation_fee_and_slippage() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(cfg.backtest, taker_fee_pct=Decimal("0.01"), slippage_pct=Decimal("0.01")),
    )
    rules = {
        "BTC_USDT": MarketRules(
            symbol="BTC_USDT",
            base_asset="BTC",
            quote_asset="USDT",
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
        "BTC_USDT": [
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
        initial_capital_usdt=Decimal("400"),
    )
    assert res.open_positions_at_end == 1
    assert len(res.open_positions) == 1
    assert res.open_positions[0].entry_time_ms == 2 * 3_600_000
    # Round-trip 1% fee + 1% slip each way (~4% on deployed capital) -> strictly below 400
    assert res.final_equity_usdt < Decimal("399")


def test_zero_trade_simulation_returns_zero_profit_factor() -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
    )
    rules = {
        "BTC_USDT": MarketRules(
            symbol="BTC_USDT",
            base_asset="BTC",
            quote_asset="USDT",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    candles = {"BTC_USDT": [_c(i, "100", "100", "100", "100") for i in range(4)]}
    strat = _OneShotStrategy(cfg.strategy.common, stop_price=Decimal("200"))  # invalid stop -> 0 trades
    res = run_simulation(
        config=cfg,
        strategy=strat,
        candles_by_symbol=candles,
        market_rules=rules,
        initial_capital_usdt=Decimal("400"),
    )
    assert res.trade_count == 0
    assert res.profit_factor == Decimal("0")


def test_format_trades_report_includes_closed_and_open_trades(tmp_path: Path) -> None:
    cfg = load_config()
    cfg = replace(
        cfg,
        exchange=replace(cfg.exchange, watchlist=("BTC_USDT",)),
        strategy=replace(cfg.strategy, mtf=replace(cfg.strategy.mtf, enabled=False)),
        backtest=replace(
            cfg.backtest,
            taker_fee_pct=Decimal("0.002"),
            slippage_pct=Decimal("0.002"),
            trades_report_path=str(tmp_path / "trades.md"),
        ),
    )
    rules = {
        "BTC_USDT": MarketRules(
            symbol="BTC_USDT",
            base_asset="BTC",
            quote_asset="USDT",
            price_scale=2,
            quantity_scale=4,
            min_amount=Decimal("1"),
            min_quantity=Decimal("0.0001"),
            state="NORMAL",
        )
    }
    candles = {
        "BTC_USDT": [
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
        initial_capital_usdt=Decimal("400"),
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
    assert "| `BTC_USDT` | 1 | 0.0% |" in md
    assert "| **Total** | **1** | **0.0%** | N/A |" in md
    assert "## 2. Closed Buy/Sell Trades" in md
    assert "| 1 | `BTC_USDT` | 1970-01-01 02:00 |" in md
    assert "`STOP_TRIGGERED`" in md
    assert "## 3. Open Positions at End of Window" in md
