"""Poloniex Spot V3 REST API adapter (public market data + HMAC-SHA256 private execution)."""

from __future__ import annotations

import base64
from decimal import Decimal
import hashlib
import hmac
import json
import time
from typing import Any, Callable, Sequence
import urllib.parse

import httpx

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
)
from config import ExchangeConfig
from ops.rate_limit import TokenBucketRateLimiter, compute_backoff_delay, parse_retry_after


class ExchangeAPIError(RuntimeError):
    """Raised when the exchange REST API returns an unrecoverable error."""


class PrivateWriteBlockedError(ExchangeAPIError):
    """Raised when a private write operation is attempted while writes are disabled."""


def _to_decimal(value: Any, field_name: str) -> Decimal:
    try:
        dec = Decimal(str(value))
    except Exception as exc:
        raise ExchangeAPIError(f"Invalid Decimal for {field_name}: {value!r}") from exc
    if not dec.is_finite():
        raise ExchangeAPIError(f"Non-finite Decimal for {field_name}: {value!r}")
    return dec


def _default_clock_ms() -> int:
    return int(time.time() * 1000)


def _validate_order_side(side: str) -> str:
    norm_side = side.strip().upper()
    if norm_side not in {"BUY", "SELL"}:
        raise ValueError(f"Unsupported order side: {side!r}")
    return norm_side


def sign_poloniex_request(
    method: str,
    path: str,
    *,
    api_secret: str,
    timestamp_ms: int,
    params: dict[str, Any] | None = None,
    body_str: str | None = None,
) -> str:
    """Compute Base64 HMAC-SHA256 signature for Poloniex Spot V3 REST requests."""
    norm_method = method.upper()
    if body_str is not None:
        param_line = f"requestBody={body_str}&signTimestamp={timestamp_ms}"
    else:
        merged: dict[str, str] = {
            str(k): str(v) for k, v in (params or {}).items() if v is not None
        }
        merged["signTimestamp"] = str(timestamp_ms)
        sorted_items = sorted(merged.items(), key=lambda kv: kv[0])
        param_line = urllib.parse.urlencode(sorted_items, safe="")

    request_string = f"{norm_method}\n{path}\n{param_line}"
    digest = hmac.new(
        api_secret.encode("utf-8"),
        request_string.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("utf-8")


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
        api_key: str | None = None,
        api_secret: str | None = None,
        allow_private_writes: bool = False,
        http_client: httpx.Client | None = None,
        rate_limiter: TokenBucketRateLimiter | None = None,
        private_rate_limiter: TokenBucketRateLimiter | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock_ms: Callable[[], int] = _default_clock_ms,
    ) -> None:
        self._config = config
        self._api_key = api_key
        self._api_secret = api_secret
        self._allow_private_writes = allow_private_writes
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
        self._private_rate_limiter = private_rate_limiter or TokenBucketRateLimiter(
            requests_per_second=config.private_rate_limit_requests_per_second,
            burst=config.private_rate_limit_burst,
            sleeper=sleeper,
        )
        self._sleeper = sleeper
        self._clock_ms = clock_ms

    @property
    def allow_private_writes(self) -> bool:
        """Return whether private exchange writes are permitted."""
        return self._allow_private_writes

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
                    delay = compute_backoff_delay(
                        attempt,
                        self._config.retry_backoff_seconds,
                        self._config.max_retry_delay_seconds,
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if resp.status_code == 429:
                last_error_msg = f"Poloniex HTTP 429 on GET {path}: {resp.text[:200]}"
                retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                delay = compute_backoff_delay(
                    attempt,
                    self._config.retry_backoff_seconds,
                    self._config.max_retry_delay_seconds,
                    retry_after_seconds=retry_after,
                )
                self._rate_limiter.penalize(delay)
                if attempt + 1 < attempts:
                    continue
                break

            if resp.status_code >= 500:
                last_error_msg = f"Poloniex HTTP {resp.status_code} on GET {path}: {resp.text[:200]}"
                if attempt + 1 < attempts:
                    delay = compute_backoff_delay(
                        attempt,
                        self._config.retry_backoff_seconds,
                        self._config.max_retry_delay_seconds,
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

    def _private_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        is_write: bool = False,
        allow_404_none: bool = False,
    ) -> Any:
        norm_method = method.upper()
        if is_write and not self._allow_private_writes:
            raise PrivateWriteBlockedError(
                f"Private write {norm_method} {path} blocked while allow_private_writes is disabled."
            )
        if not self._api_key or not self._api_secret:
            raise ExchangeAPIError(f"Missing Poloniex API credentials for private {norm_method} {path}.")

        body_str: str | None = None
        if json_body is not None:
            body_str = json.dumps(json_body, separators=(",", ":"), sort_keys=False)

        attempts = self._config.max_retries + 1
        last_error_msg = ""
        # Never blindly retry POST/PUT cancel-replace transport/5xx errors without reconciliation.
        allow_transient_retry = norm_method in {"GET", "DELETE"}

        for attempt in range(attempts):
            self._private_rate_limiter.acquire()
            ts_ms = self._clock_ms()
            signature = sign_poloniex_request(
                norm_method,
                path,
                api_secret=self._api_secret,
                timestamp_ms=ts_ms,
                params=params,
                body_str=body_str,
            )
            headers = {
                "Accept": "application/json",
                "key": self._api_key,
                "signatureMethod": "hmacSHA256",
                "signatureVersion": "2",
                "signTimestamp": str(ts_ms),
                "signature": signature,
                "recvWindow": str(self._config.recv_window_ms),
            }
            if body_str is not None:
                headers["Content-Type"] = "application/json"

            try:
                resp = self._client.request(
                    norm_method,
                    path,
                    params=params if body_str is None else None,
                    content=body_str.encode("utf-8") if body_str is not None else None,
                    headers=headers,
                )
            except httpx.TransportError as exc:
                last_error_msg = str(exc)
                if allow_transient_retry and attempt + 1 < attempts:
                    delay = compute_backoff_delay(
                        attempt,
                        self._config.retry_backoff_seconds,
                        self._config.max_retry_delay_seconds,
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if resp.status_code == 429:
                last_error_msg = f"Poloniex HTTP 429 on {norm_method} {path}: {resp.text[:200]}"
                retry_after = parse_retry_after(resp.headers.get("Retry-After"))
                delay = compute_backoff_delay(
                    attempt,
                    self._config.retry_backoff_seconds,
                    self._config.max_retry_delay_seconds,
                    retry_after_seconds=retry_after,
                )
                self._private_rate_limiter.penalize(delay)
                if attempt + 1 < attempts:
                    continue
                break

            if resp.status_code >= 500:
                last_error_msg = (
                    f"Poloniex HTTP {resp.status_code} on {norm_method} {path}: {resp.text[:200]}"
                )
                if allow_transient_retry and attempt + 1 < attempts:
                    delay = compute_backoff_delay(
                        attempt,
                        self._config.retry_backoff_seconds,
                        self._config.max_retry_delay_seconds,
                    )
                    if delay > 0:
                        self._sleeper(delay)
                    continue
                break

            if allow_404_none and resp.status_code == 404:
                return None

            if resp.status_code >= 400:
                raise ExchangeAPIError(
                    f"Poloniex client error {resp.status_code} on {norm_method} {path}: {resp.text[:200]}"
                )

            if not resp.content:
                return {}
            return resp.json()

        raise ExchangeAPIError(
            f"Poloniex {norm_method} {path} failed after {attempts} attempts: {last_error_msg}"
        )

    # Public market data methods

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
            if "tradeEnable" not in item:
                raise ExchangeAPIError(f"Missing 'tradeEnable' field in /v2/currencies for {coin}")
            networks = item.get("networkList") or []
            deposit_ok = any(bool(n.get("depositEnable", False)) for n in networks)
            withdraw_ok = any(bool(n.get("withdrawalEnable", False)) for n in networks)
            delisted = bool(item.get("delisted", False))
            trading_ok = bool(item["tradeEnable"]) and not delisted
            state = "DELISTED" if delisted else ("NORMAL" if trading_ok else "DISABLED")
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
        payload = self._get_json(
            f"/markets/{symbol}/orderBook",
            params={"limit": self._config.orderbook_depth_limit},
        )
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

    # Private account & execution methods

    def get_balances(self) -> dict[str, Balance]:
        """Fetch SPOT balances by asset via GET /accounts/balances."""
        payload = self._private_request("GET", "/accounts/balances", is_write=False)
        if not isinstance(payload, list):
            raise ExchangeAPIError(f"Expected list from /accounts/balances, got {type(payload).__name__}")

        spot_entries: list[dict[str, Any]] = []
        for acct in payload:
            acct_type = str(acct.get("accountType", "")).upper()
            if acct_type == "SPOT" or not acct_type:
                spot_entries.extend(acct.get("balances") or [])

        if not spot_entries and len(payload) == 1:
            spot_entries = list(payload[0].get("balances") or [])

        balances: dict[str, Balance] = {}
        for item in spot_entries:
            asset = str(item.get("currency", "")).upper()
            if not asset:
                continue
            balances[asset] = Balance(
                asset=asset,
                available=_to_decimal(item.get("available", "0"), f"{asset}.available"),
                held=_to_decimal(item.get("hold", "0"), f"{asset}.hold"),
            )
        return balances

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[WalletActivity]:
        """Fetch completed deposits and withdrawals via GET /wallets/activity (Unix seconds query)."""
        payload = self._private_request(
            "GET",
            "/wallets/activity",
            params={"start": str(start_time_ms // 1000), "end": str(end_time_ms // 1000)},
            is_write=False,
        )
        if not isinstance(payload, dict):
            raise ExchangeAPIError(f"Expected dict from /wallets/activity, got {type(payload).__name__}")

        activities: list[WalletActivity] = []
        for activity_type, key in (("DEPOSIT", "deposits"), ("WITHDRAWAL", "withdrawals")):
            rows = payload.get(key) or []
            for idx, item in enumerate(rows):
                raw_status = str(item.get("status", "")).upper()
                status = "COMPLETED" if raw_status == "COMPLETE" else raw_status
                tx_id = str(item.get("txId") or item.get("id") or f"{activity_type}_{idx}_{item.get('timestamp', 0)}")
                asset = str(item.get("currency") or item.get("coin") or "").upper()
                if not asset:
                    continue
                amount = _to_decimal(item.get("amount", "0"), f"wallet.{tx_id}.amount")
                raw_ts = int(item.get("timestamp") or item.get("createTime") or item.get("updateTime") or 0)
                ts_ms = raw_ts * 1000 if 0 < raw_ts < 10_000_000_000 else raw_ts
                activities.append(
                    WalletActivity(
                        tx_id=tx_id,
                        activity_type=activity_type,
                        asset=asset,
                        amount=amount,
                        status=status,
                        timestamp_ms=ts_ms,
                    )
                )
        activities.sort(key=lambda a: a.timestamp_ms)
        return activities

    def _fetch_order_fill(
        self,
        order_id: str,
        *,
        symbol: str,
        side: str,
        client_order_id: str,
    ) -> OrderFill:
        details = self._private_request("GET", f"/orders/{order_id}", is_write=False)
        if not isinstance(details, dict):
            raise ExchangeAPIError(f"Expected dict from /orders/{order_id}")

        filled_qty = _to_decimal(details.get("filledQuantity", "0"), "filledQuantity")
        filled_amount = _to_decimal(details.get("filledAmount", "0"), "filledAmount")
        avg_price_raw = details.get("avgPrice")
        avg_price = (
            _to_decimal(avg_price_raw, "avgPrice")
            if avg_price_raw not in (None, "", "0", 0)
            else (filled_amount / filled_qty if filled_qty > Decimal("0") else Decimal("0"))
        )
        fee = _to_decimal(details.get("fee", "0") or "0", "fee")
        fee_currency = str(details.get("feeCurrency") or self._config.quote_currency).upper()
        status = str(details.get("state") or "UNKNOWN").upper()
        return OrderFill(
            order_id=str(details.get("id") or order_id),
            client_order_id=str(details.get("clientOrderId") or client_order_id),
            symbol=str(details.get("symbol") or symbol),
            side=str(details.get("side") or side).upper(),
            filled_qty=filled_qty,
            avg_price=avg_price,
            fee=fee,
            fee_currency=fee_currency,
            status=status,
        )

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Submit a marketable LIMIT IOC order via POST /orders and resolve exact fills."""
        norm_side = _validate_order_side(side)
        payload = {
            "symbol": symbol,
            "side": norm_side,
            "type": "LIMIT",
            "timeInForce": "IOC",
            "quantity": str(quantity),
            "price": str(limit_price),
            "clientOrderId": client_order_id,
        }
        resp = self._private_request("POST", "/orders", json_body=payload, is_write=True)
        order_id = str((resp or {}).get("id") or "")
        if not order_id:
            raise ExchangeAPIError(f"Missing order id in POST /orders response: {resp!r}")
        return self._fetch_order_fill(order_id, symbol=symbol, side=norm_side, client_order_id=client_order_id)

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Submit an urgent MARKET order via POST /orders (BUY uses quote amount; SELL uses base quantity)."""
        norm_side = _validate_order_side(side)
        payload: dict[str, Any] = {
            "symbol": symbol,
            "side": norm_side,
            "type": "MARKET",
            "clientOrderId": client_order_id,
        }
        if norm_side == "BUY":
            payload["amount"] = str(quantity)
        else:
            payload["quantity"] = str(quantity)

        resp = self._private_request("POST", "/orders", json_body=payload, is_write=True)
        order_id = str((resp or {}).get("id") or "")
        if not order_id:
            raise ExchangeAPIError(f"Missing order id in POST /orders MARKET response: {resp!r}")
        return self._fetch_order_fill(order_id, symbol=symbol, side=norm_side, client_order_id=client_order_id)

    @staticmethod
    def _parse_stop_order(item: dict[str, Any], *, fallback_symbol: str = "", fallback_side: str = "") -> StopOrder:
        fill_price_raw = item.get("avgPrice") or item.get("price")
        fill_price = (
            _to_decimal(fill_price_raw, "stop.fill_price")
            if fill_price_raw not in (None, "", "0", 0)
            else None
        )
        fee_raw = item.get("fee")
        fee_usdt = _to_decimal(fee_raw, "stop.fee") if fee_raw not in (None, "") else None
        raw_state = str(item.get("state") or "PENDING").upper()
        state = "PENDING" if raw_state == "PENDING_NEW" else raw_state
        return StopOrder(
            smart_order_id=str(item.get("id") or ""),
            client_order_id=str(item.get("clientOrderId") or ""),
            symbol=str(item.get("symbol") or fallback_symbol),
            side=str(item.get("side") or fallback_side).upper(),
            quantity=_to_decimal(item.get("quantity", "0") or "0", "stop.quantity"),
            stop_price=_to_decimal(item.get("stopPrice", "0") or "0", "stop.stopPrice"),
            state=state,
            fill_price=fill_price,
            fee_usdt=fee_usdt,
        )

    def create_stop_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        """Create a protective STOP Smart Order via POST /smartorders."""
        norm_side = _validate_order_side(side)
        payload = {
            "symbol": symbol,
            "side": norm_side,
            "type": "STOP",
            "quantity": str(quantity),
            "stopPrice": str(stop_price),
            "timeInForce": "GTC",
            "clientOrderId": client_order_id,
        }
        resp = self._private_request("POST", "/smartorders", json_body=payload, is_write=True)
        smart_id = str((resp or {}).get("id") or "")
        if not smart_id:
            raise ExchangeAPIError(f"Missing id in POST /smartorders response: {resp!r}")
        return StopOrder(
            smart_order_id=smart_id,
            client_order_id=str((resp or {}).get("clientOrderId") or client_order_id),
            symbol=symbol,
            side=norm_side,
            quantity=quantity,
            stop_price=stop_price,
            state="PENDING",
        )

    def replace_stop_order(
        self,
        smart_order_id: str,
        new_stop_price: Decimal,
        client_order_id: str,
    ) -> StopOrder:
        """Atomically cancel-replace an existing STOP Smart Order with proceedOnFailure=False."""
        payload = {
            "stopPrice": str(new_stop_price),
            "clientOrderId": client_order_id,
            "proceedOnFailure": False,
        }
        resp = self._private_request(
            "PUT",
            f"/smartorders/{smart_order_id}",
            json_body=payload,
            is_write=True,
        )
        new_id = str((resp or {}).get("id") or smart_order_id)
        return StopOrder(
            smart_order_id=new_id,
            client_order_id=str((resp or {}).get("clientOrderId") or client_order_id),
            symbol=str((resp or {}).get("symbol") or ""),
            side=str((resp or {}).get("side") or "SELL").upper(),
            quantity=_to_decimal((resp or {}).get("quantity", "0") or "0", "replace_stop.quantity"),
            stop_price=new_stop_price,
            state="PENDING",
        )

    def cancel_stop_order(self, smart_order_id: str) -> None:
        """Cancel a single STOP Smart Order via DELETE /smartorders/{id}."""
        self._private_request("DELETE", f"/smartorders/{smart_order_id}", is_write=True, allow_404_none=True)

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        """Cancel all resting standard orders via DELETE /orders."""
        body: dict[str, Any] | None = None
        if symbols:
            body = {"symbols": list(symbols)}
        self._private_request("DELETE", "/orders", json_body=body, is_write=True)

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        """Cancel all resting Smart Orders via DELETE /smartorders (used during /flatten)."""
        body: dict[str, Any] | None = None
        if symbols:
            body = {"symbols": list(symbols)}
        self._private_request("DELETE", "/smartorders", json_body=body, is_write=True)

    def list_open_stop_orders(self) -> list[StopOrder]:
        """List currently active Smart Orders via GET /smartorders."""
        payload = self._private_request("GET", "/smartorders", is_write=False)
        if not isinstance(payload, list):
            raise ExchangeAPIError(f"Expected list from GET /smartorders, got {type(payload).__name__}")
        return [self._parse_stop_order(item) for item in payload]

    def get_stop_order(self, smart_order_id: str) -> StopOrder | None:
        """Fetch a single Smart Order via GET /smartorders/{id}."""
        payload = self._private_request(
            "GET",
            f"/smartorders/{smart_order_id}",
            is_write=False,
            allow_404_none=True,
        )
        if payload is None:
            return None
        if isinstance(payload, list):
            if not payload:
                return None
            payload = payload[0]
        if not isinstance(payload, dict):
            raise ExchangeAPIError(f"Unexpected response from GET /smartorders/{smart_order_id}")
        return self._parse_stop_order(payload)
