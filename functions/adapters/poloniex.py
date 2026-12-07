"""Poloniex Spot REST API adapter (Stage 1 public market data + Stage 2 private stubs)."""

from __future__ import annotations

from decimal import Decimal
import time
from typing import Any, Callable, Sequence

import httpx

from functions.adapters.base import (
    Balance,
    Candle,
    CurrencyHealth,
    ExchangeAdapter,
    MarketRules,
    OrderBookTop,
    OrderFill,
    StopOrder,
    WalletActivity,
)
from functions.config import ExchangeConfig
from functions.ops.rate_limit import TokenBucketRateLimiter, parse_retry_after


class ExchangeAPIError(RuntimeError):
    """Raised when the exchange REST API returns an unrecoverable error."""


def _to_decimal(value: Any, field_name: str) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise ExchangeAPIError(f"Invalid Decimal for {field_name}: {value!r}") from exc


def parse_poloniex_candle(row: Sequence[Any]) -> Candle:
    """Parse a single Poloniex V3 candle array into a normalized Candle."""
    if len(row) < 14:
        raise ExchangeAPIError(f"Unexpected Poloniex candle row length {len(row)}: {row!r}")
    return Candle(
        open_time_ms=int(row[12]),
        close_time_ms=int(row[13]),
        open=_to_decimal(row[2], "open"),
        high=_to_decimal(row[1], "high"),
        low=_to_decimal(row[0], "low"),
        close=_to_decimal(row[3], "close"),
        volume=_to_decimal(row[5], "quantity"),
        quote_volume=_to_decimal(row[4], "amount"),
    )


class PoloniexSpotAdapter(ExchangeAdapter):
    """Poloniex Spot V3 REST adapter."""

    def __init__(
        self,
        config: ExchangeConfig,
        *,
        http_client: httpx.Client | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            base_url=config.base_url,
            timeout=float(config.request_timeout_seconds),
            headers={"Accept": "application/json"},
        )
        self._rate_limiter = rate_limiter or TokenBucketRateLimiter(
            requests_per_second=config.rate_limit_requests_per_second,
            burst=config.rate_limit_burst,
            sleeper=sleeper,
        )
        self._sleeper = sleeper

    def close(self) -> None:
        """Close the underlying HTTP client if owned by this adapter."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> PoloniexSpotAdapter:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        attempts = self._config.max_retries + 1
        last_error_msg = ""
        for attempt in range(attempts):
            self._rate_limiter.acquire()
            try:
                resp = self._client.get(path, params=params)
            except httpx.TransportError as exc:
                last_error_msg = str(exc)
                if attempt + 1 < attempts:
                    delay = min(
                        self._config.max_retry_delay_seconds,
                        self._config.retry_backoff_seconds * (2**attempt),
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if resp.status_code == 429:
                last_error_msg = f"Poloniex HTTP 429 on GET {path}: {resp.text[:200]}"
                retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                backoff = self._config.retry_backoff_seconds * (2**attempt)
                delay = min(
                    self._config.max_retry_delay_seconds,
                    max(backoff, retry_after or 0.0),
                )
                self._rate_limiter.penalize(delay)
                if attempt + 1 < attempts:
                    continue
                break

            if resp.status_code >= 500:
                last_error_msg = f"Poloniex HTTP {resp.status_code} on GET {path}: {resp.text[:200]}"
                if attempt + 1 < attempts:
                    delay = min(
                        self._config.max_retry_delay_seconds,
                        self._config.retry_backoff_seconds * (2**attempt),
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if resp.status_code >= 400:
                raise ExchangeAPIError(
                    f"Poloniex client error {resp.status_code} on GET {path}: {resp.text[:200]}"
                )

            return resp.json()

        raise ExchangeAPIError(f"Poloniex GET {path} failed after {attempts} attempts: {last_error_msg}")

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        """Fetch precision and minimum order rules for requested symbols."""
        target_set = set(symbols)
        payload = self._get_json("/markets")
        if not isinstance(payload, list):
            raise ExchangeAPIError(f"Expected list from /markets, got {type(payload).__name__}")

        rules: dict[str, MarketRules] = {}
        for item in payload:
            symbol = str(item.get("symbol", ""))
            if symbol not in target_set:
                continue
            limit = item.get("symbolTradeLimit") or {}
            rules[symbol] = MarketRules(
                symbol=symbol,
                base_asset=str(item.get("baseCurrencyName", "")),
                quote_asset=str(item.get("quoteCurrencyName", "")),
                price_scale=int(limit["priceScale"]),
                quantity_scale=int(limit["quantityScale"]),
                min_amount=_to_decimal(limit["minAmount"], f"{symbol}.minAmount"),
                min_quantity=_to_decimal(limit["minQuantity"], f"{symbol}.minQuantity"),
                state=str(item.get("state", "UNKNOWN")),
            )

        missing = [s for s in symbols if s not in rules]
        if missing:
            raise ExchangeAPIError(f"Symbols not found in Poloniex /markets: {missing}")
        return rules

    def get_currency_health(self, assets: Sequence[str]) -> dict[str, CurrencyHealth]:
        """Fetch operational deposit/withdrawal/trading flags from /v2/currencies."""
        target_set = {a.upper() for a in assets}
        payload = self._get_json("/v2/currencies")
        if not isinstance(payload, list):
            raise ExchangeAPIError(f"Expected list from /v2/currencies, got {type(payload).__name__}")

        health: dict[str, CurrencyHealth] = {}
        for item in payload:
            coin = str(item.get("coin", "")).upper()
            if coin not in target_set:
                continue
            networks = item.get("networkList") or []
            deposit_ok = any(bool(n.get("depositEnable", False)) for n in networks)
            withdraw_ok = any(bool(n.get("withdrawalEnable", False)) for n in networks)
            trading_ok = bool(item.get("tradingEnable", True))
            state = "NORMAL" if trading_ok else "DISABLED"
            health[coin] = CurrencyHealth(
                asset=coin,
                deposit_enabled=deposit_ok,
                withdrawal_enabled=withdraw_ok,
                trading_enabled=trading_ok,
                state=state,
            )

        missing = [a for a in assets if a.upper() not in health]
        if missing:
            raise ExchangeAPIError(f"Assets not found in Poloniex /v2/currencies: {missing}")
        return health

    def get_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> list[Candle]:
        """Fetch OHLCV candles ordered ascending by open_time_ms."""
        params: dict[str, Any] = {
            "interval": interval,
            "limit": limit,
        }
        if start_time_ms is not None:
            params["startTime"] = start_time_ms
        if end_time_ms is not None:
            params["endTime"] = end_time_ms

        payload = self._get_json(f"/markets/{symbol}/candles", params=params)
        if not isinstance(payload, list):
            raise ExchangeAPIError(f"Expected list from candles for {symbol}, got {type(payload).__name__}")

        candles = [parse_poloniex_candle(row) for row in payload]
        candles.sort(key=lambda c: c.open_time_ms)
        return candles

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        """Fetch best bid, best ask, and top-of-book depth."""
        payload = self._get_json(f"/markets/{symbol}/orderBook", params={"limit": 5})
        bids = payload.get("bids") or []
        asks = payload.get("asks") or []
        if len(bids) < 2 or len(asks) < 2:
            raise ExchangeAPIError(f"Empty order book returned for {symbol}")
        return OrderBookTop(
            symbol=symbol,
            best_bid=_to_decimal(bids[0], "best_bid"),
            best_bid_size=_to_decimal(bids[1], "best_bid_size"),
            best_ask=_to_decimal(asks[0], "best_ask"),
            best_ask_size=_to_decimal(asks[1], "best_ask_size"),
            timestamp_ms=int(payload.get("ts") or payload.get("time") or 0),
        )

    # Stage 2 private methods (explicitly unimplemented in Stage 1)

    def get_balances(self) -> dict[str, Balance]:
        raise NotImplementedError("Private balance endpoints are implemented in Stage 2.")

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[WalletActivity]:
        raise NotImplementedError("Private wallet activity endpoint is implemented in Stage 2.")

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        raise NotImplementedError("Private order endpoints are implemented in Stage 2.")

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        raise NotImplementedError("Private order endpoints are implemented in Stage 2.")

    def create_stop_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        raise NotImplementedError("Private Smart Order endpoints are implemented in Stage 2.")

    def replace_stop_order(
        self,
        smart_order_id: str,
        new_stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        raise NotImplementedError("Private Smart Order endpoints are implemented in Stage 2.")

    def cancel_stop_order(self, smart_order_id: str) -> None:
        raise NotImplementedError("Private Smart Order endpoints are implemented in Stage 2.")

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        raise NotImplementedError("Private order endpoints are implemented in Stage 2.")

    def list_open_stop_orders(self) -> list[StopOrder]:
        raise NotImplementedError("Private Smart Order endpoints are implemented in Stage 2.")
