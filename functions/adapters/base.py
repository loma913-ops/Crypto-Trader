"""Abstract ExchangeAdapter protocol and normalized Decimal domain models."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, Sequence


class ExchangeAPIError(RuntimeError):
    """Raised when the exchange REST API returns an unrecoverable error."""


class PrivateWriteBlockedError(ExchangeAPIError):
    """Raised when a private write operation is attempted while writes are disabled."""


@dataclass(frozen=True)
class TradeTick:
    """Normalized public trade tick for historical OHLCV aggregation."""

    price: Decimal
    volume: Decimal
    time_ms: int
    side: str


def validate_order_side(side: str) -> str:
    """Normalize and validate an order side ('BUY' or 'SELL')."""
    norm_side = side.strip().upper()
    if norm_side not in {"BUY", "SELL"}:
        raise ValueError(f"Unsupported order side: {side!r}")
    return norm_side


def split_symbol(symbol: str, quote_currency: str) -> tuple[str, str]:
    """Split a spot symbol like 'BTC_USDC' into uppercase (base_asset, quote_asset)."""
    norm_symbol = symbol.strip().upper()
    norm_quote = quote_currency.strip().upper()
    suffix = f"_{norm_quote}"
    if norm_quote and norm_symbol.endswith(suffix):
        base = norm_symbol[: -len(suffix)]
        if base:
            return base, norm_quote
    if "_" in norm_symbol:
        base, quote = norm_symbol.split("_", 1)
        if base and quote:
            return base, quote
    raise ValueError(f"Cannot split symbol {symbol!r} into base and quote assets")


@dataclass(frozen=True)
class Candle:
    """Normalized closed OHLCV bar ordered ascending by open_time_ms."""

    open_time_ms: int
    close_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    quote_volume: Decimal


@dataclass(frozen=True)
class MarketRules:
    """Normalized spot symbol precision and minimum order rules."""

    symbol: str
    base_asset: str
    quote_asset: str
    price_scale: int
    quantity_scale: int
    min_amount: Decimal
    min_quantity: Decimal
    state: str

    @property
    def tick_size(self) -> Decimal:
        """Minimum price increment."""
        return Decimal("1") / (Decimal("10") ** self.price_scale)

    @property
    def lot_size(self) -> Decimal:
        """Minimum base quantity increment."""
        return Decimal("1") / (Decimal("10") ** self.quantity_scale)

    @property
    def is_tradable(self) -> bool:
        """Return True when the market is active for normal trading."""
        return self.state.upper() == "NORMAL"


@dataclass(frozen=True)
class CurrencyHealth:
    """Operational status for an individual asset on the exchange."""

    asset: str
    deposit_enabled: bool
    withdrawal_enabled: bool
    trading_enabled: bool
    state: str


@dataclass(frozen=True)
class OrderBookTop:
    """Top-of-book best bid/ask snapshot."""

    symbol: str
    best_bid: Decimal
    best_bid_size: Decimal
    best_ask: Decimal
    best_ask_size: Decimal
    timestamp_ms: int


@dataclass(frozen=True)
class Balance:
    """Spot balance for a single asset."""

    asset: str
    available: Decimal
    held: Decimal

    @property
    def total(self) -> Decimal:
        """Total balance (available + held)."""
        return self.available + self.held


@dataclass(frozen=True)
class WalletActivity:
    """Completed external deposit or withdrawal record."""

    tx_id: str
    activity_type: str
    asset: str
    amount: Decimal
    status: str
    timestamp_ms: int


@dataclass(frozen=True)
class OrderFill:
    """Normalized execution summary for a spot order."""

    order_id: str
    client_order_id: str
    symbol: str
    side: str
    filled_qty: Decimal
    avg_price: Decimal
    fee: Decimal
    fee_currency: str
    status: str


@dataclass(frozen=True)
class StopOrder:
    """Normalized exchange-native protective STOP order."""

    smart_order_id: str
    client_order_id: str
    symbol: str
    side: str
    quantity: Decimal
    stop_price: Decimal
    state: str
    fill_price: Decimal | None = None
    fee_usdc: Decimal | None = None


class ExchangeAdapter(Protocol):
    """Portable exchange interface isolating API, signing, and rounding details."""

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        """Fetch precision and minimum order rules for requested symbols."""
        ...

    def get_currency_health(self, assets: Sequence[str]) -> dict[str, CurrencyHealth]:
        """Fetch operational deposit/withdrawal/trading flags for assets."""
        ...

    def get_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> list[Candle]:
        """Fetch OHLCV candles ordered ascending by open_time_ms."""
        ...

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        """Fetch best bid, best ask, and top-of-book depth."""
        ...

    def get_balances(self) -> dict[str, Balance]:
        """Fetch spot balances by asset."""
        ...

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[WalletActivity]:
        """Fetch deposit and withdrawal history in the given UTC ms window."""
        ...

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Submit a marketable LIMIT IOC order."""
        ...

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Submit an urgent MARKET order (SELL uses base quantity; BUY uses quote amount)."""
        ...

    def create_stop_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        """Create an exchange-native protective STOP order."""
        ...

    def replace_stop_order(
        self,
        smart_order_id: str,
        new_stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        """Atomically cancel-replace an existing STOP order."""
        ...

    def cancel_stop_order(self, smart_order_id: str) -> None:
        """Cancel a single STOP order."""
        ...

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        """Cancel all resting orders for the given symbols or entire account."""
        ...

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        """Cancel all resting STOP orders for the given symbols or entire account."""
        ...

    def list_open_stop_orders(self) -> list[StopOrder]:
        """List all currently active STOP orders."""
        ...

    def get_stop_order(self, smart_order_id: str) -> StopOrder | None:
        """Fetch a single STOP order by smart_order_id, or None if not found."""
        ...
