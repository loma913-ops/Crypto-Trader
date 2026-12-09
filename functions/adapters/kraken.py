"""Kraken Pro Spot REST API adapter (public market data + HMAC-SHA512 private execution)."""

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
    ExchangeAPIError,
    ExchangeAdapter,
    MarketRules,
    OrderBookTop,
    OrderFill,
    PrivateWriteBlockedError,
    StopOrder,
    TradeTick,
    WalletActivity,
    split_symbol,
    validate_order_side,
)
from config import ExchangeConfig, KRAKEN_CANDLE_INTERVAL_SECONDS
from ops.rate_limit import TokenBucketRateLimiter, compute_backoff_delay, parse_retry_after


_MAX_ERROR_BODY_CHARS = 200
_LEDGER_PAGE_SIZE = 50
_CANCEL_BATCH_SIZE = 50
_STOP_ORDER_TYPES = frozenset({"stop-loss", "stop-loss-limit"})

KRAKEN_INTERVAL_MINUTES: dict[str, int] = {
    interval: seconds // 60 for interval, seconds in KRAKEN_CANDLE_INTERVAL_SECONDS.items()
}

_LEGACY_ASSET_MAP: dict[str, str] = {
    "XXBT": "BTC",
    "XBT": "BTC",
    "XETH": "ETH",
    "XXDG": "DOGE",
    "XDG": "DOGE",
    "XXLM": "XLM",
    "XXRP": "XRP",
    "XLTC": "LTC",
    "XXMR": "XMR",
    "XZEC": "ZEC",
    "XREP": "REP",
    "XMLN": "MLN",
    "XETC": "ETC",
    "ZUSD": "USD",
    "ZEUR": "EUR",
    "ZGBP": "GBP",
    "ZCAD": "CAD",
    "ZJPY": "JPY",
    "ZAUD": "AUD",
    "ZCHF": "CHF",
}

_NON_DEGRADED_PAIR_STATUSES = frozenset({"online"})


class _KrakenRateLimitError(ExchangeAPIError):
    """Internal signal that Kraken returned an API-level rate limit error."""


class _KrakenTransientError(ExchangeAPIError):
    """Internal signal that Kraken returned a transient service error."""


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


def _req_nonempty_str_field(mapping: dict[str, Any], key: str, context: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ExchangeAPIError(f"Missing or empty {key!r} in {context}")
    return val.strip()


def sign_kraken_request(
    uri_path: str,
    *,
    nonce: str,
    post_data: str,
    api_secret: str,
) -> str:
    """Compute Base64 HMAC-SHA512 API-Sign header for Kraken Spot private REST requests."""
    try:
        decoded_secret = base64.b64decode(api_secret, validate=True)
    except Exception as exc:
        raise ExchangeAPIError("Invalid Base64 Kraken API secret.") from exc

    sha256_digest = hashlib.sha256((nonce + post_data).encode("utf-8")).digest()
    hmac_message = uri_path.encode("utf-8") + sha256_digest
    signature = hmac.new(decoded_secret, hmac_message, hashlib.sha512).digest()
    return base64.b64encode(signature).decode("utf-8")


def normalize_kraken_asset(
    raw_asset: str,
    *,
    assets_meta: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """Normalize a Kraken asset code to canonical uppercase symbol; None for earn/staking suffixes."""
    cleaned = raw_asset.strip().upper()
    if not cleaned:
        return None
    if "." in cleaned:
        # Exclude yield/staking/earn/hold sub-balances (e.g. ETH.S, BTC.B, USDC.F, DOT.M).
        return None
    if cleaned in _LEGACY_ASSET_MAP:
        return _LEGACY_ASSET_MAP[cleaned]
    if assets_meta and cleaned in assets_meta:
        alt = assets_meta[cleaned].get("altname")
        if isinstance(alt, str) and alt.strip():
            alt_up = alt.strip().upper()
            return _LEGACY_ASSET_MAP.get(alt_up, alt_up)
    return cleaned


def parse_kraken_ohlc(row: Sequence[Any], interval_seconds: int) -> Candle:
    """Parse a single Kraken /0/public/OHLC array into a normalized Candle."""
    if len(row) < 8:
        raise ExchangeAPIError(f"Unexpected Kraken OHLC row length {len(row)}: {row!r}")
    open_time_ms = int(row[0]) * 1000
    close_time_ms = open_time_ms + (interval_seconds * 1000) - 1
    volume = _to_decimal(row[6], "volume")
    vwap = _to_decimal(row[5], "vwap")
    return Candle(
        open_time_ms=open_time_ms,
        close_time_ms=close_time_ms,
        open=_to_decimal(row[1], "open"),
        high=_to_decimal(row[2], "high"),
        low=_to_decimal(row[3], "low"),
        close=_to_decimal(row[4], "close"),
        volume=volume,
        quote_volume=volume * vwap,
    )


def _is_rate_limit_error(errors: Sequence[str]) -> bool:
    return any("rate limit exceeded" in err.lower() for err in errors)


def _is_transient_error(errors: Sequence[str]) -> bool:
    for err in errors:
        low = err.lower()
        if "eservice:unavailable" in low or "eservice:busy" in low or "etimeout" in low:
            return True
    return False


def _is_unknown_order_error(errors: Sequence[str]) -> bool:
    for err in errors:
        low = err.lower()
        if "unknown order" in low:
            return True
    return False


class KrakenSpotAdapter(ExchangeAdapter):
    """Kraken Pro Spot REST adapter."""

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
        self._last_nonce = 0

        self._assets_cache: dict[str, dict[str, Any]] | None = None
        self._asset_pairs_cache: dict[str, dict[str, Any]] | None = None
        self._canonical_to_pair_key: dict[str, str] = {}
        self._kraken_name_to_canonical: dict[str, str] = {}

    @property
    def allow_private_writes(self) -> bool:
        """Return whether private exchange writes are permitted."""
        return self._allow_private_writes

    def close(self) -> None:
        """Close the underlying HTTP client if owned by this adapter."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> KrakenSpotAdapter:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _next_nonce(self) -> str:
        candidate = int(self._clock_ms()) * 1000
        if candidate <= self._last_nonce:
            candidate = self._last_nonce + 1
        self._last_nonce = candidate
        return str(candidate)

    @staticmethod
    def _unwrap_envelope(
        payload: Any,
        *,
        context: str,
        allow_unknown_order_none: bool = False,
    ) -> Any:
        if not isinstance(payload, dict):
            raise ExchangeAPIError(f"Expected dict from Kraken {context}, got {type(payload).__name__}")
        errors = payload.get("error")
        if not isinstance(errors, list):
            raise ExchangeAPIError(f"Missing 'error' list in Kraken {context} response")
        str_errors = [str(e) for e in errors]
        if str_errors:
            if allow_unknown_order_none and _is_unknown_order_error(str_errors):
                return None
            if _is_rate_limit_error(str_errors):
                raise _KrakenRateLimitError(f"Kraken rate limit on {context}: {str_errors}")
            if _is_transient_error(str_errors):
                raise _KrakenTransientError(f"Kraken transient error on {context}: {str_errors}")
            raise ExchangeAPIError(f"Kraken API error on {context}: {str_errors}")
        if "result" not in payload:
            raise ExchangeAPIError(f"Missing 'result' in Kraken {context} response")
        return payload["result"]

    def _public_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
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
                last_error_msg = f"Kraken HTTP 429 on GET {path}: {resp.text[:_MAX_ERROR_BODY_CHARS]}"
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
                last_error_msg = (
                    f"Kraken HTTP {resp.status_code} on GET {path}: {resp.text[:_MAX_ERROR_BODY_CHARS]}"
                )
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
                    f"Kraken client error {resp.status_code} on GET {path}: "
                    f"{resp.text[:_MAX_ERROR_BODY_CHARS]}"
                )

            try:
                return self._unwrap_envelope(resp.json(), context=f"GET {path}")
            except _KrakenRateLimitError as exc:
                last_error_msg = str(exc)
                delay = compute_backoff_delay(
                    attempt,
                    self._config.retry_backoff_seconds,
                    self._config.max_retry_delay_seconds,
                )
                self._rate_limiter.penalize(delay)
                if attempt + 1 < attempts:
                    continue
                break
            except _KrakenTransientError as exc:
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

        raise ExchangeAPIError(f"Kraken GET {path} failed after {attempts} attempts: {last_error_msg}")

    def _private_post(
        self,
        path: str,
        *,
        data: dict[str, Any] | None = None,
        is_write: bool = False,
        use_json: bool = False,
        allow_transient_retry: bool = True,
        allow_unknown_order_none: bool = False,
        token_cost: float = 1.0,
    ) -> Any:
        if is_write and not self._allow_private_writes:
            raise PrivateWriteBlockedError(
                f"Private write POST {path} blocked while allow_private_writes is disabled."
            )
        if not self._api_key or not self._api_secret:
            raise ExchangeAPIError(f"Missing Kraken API credentials for private POST {path}.")

        attempts = self._config.max_retries + 1
        last_error_msg = ""
        effective_cost = min(max(1.0, token_cost), float(self._config.private_rate_limit_burst))

        for attempt in range(attempts):
            self._private_rate_limiter.acquire(effective_cost)
            nonce = self._next_nonce()
            payload_fields: dict[str, Any] = {"nonce": int(nonce) if use_json else nonce}
            if data:
                for k, v in data.items():
                    if v is not None:
                        payload_fields[k] = v

            if use_json:
                post_data = json.dumps(payload_fields, separators=(",", ":"), sort_keys=False)
                content_type = "application/json"
            else:
                post_data = urllib.parse.urlencode(payload_fields)
                content_type = "application/x-www-form-urlencoded"

            signature = sign_kraken_request(
                path,
                nonce=nonce,
                post_data=post_data,
                api_secret=self._api_secret,
            )
            headers = {
                "Accept": "application/json",
                "Content-Type": content_type,
                "API-Key": self._api_key,
                "API-Sign": signature,
            }

            try:
                resp = self._client.post(path, content=post_data.encode("utf-8"), headers=headers)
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
                last_error_msg = f"Kraken HTTP 429 on POST {path}: {resp.text[:_MAX_ERROR_BODY_CHARS]}"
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
                    f"Kraken HTTP {resp.status_code} on POST {path}: {resp.text[:_MAX_ERROR_BODY_CHARS]}"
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

            if resp.status_code >= 400:
                raise ExchangeAPIError(
                    f"Kraken client error {resp.status_code} on POST {path}: "
                    f"{resp.text[:_MAX_ERROR_BODY_CHARS]}"
                )

            try:
                return self._unwrap_envelope(
                    resp.json(),
                    context=f"POST {path}",
                    allow_unknown_order_none=allow_unknown_order_none,
                )
            except _KrakenRateLimitError as exc:
                last_error_msg = str(exc)
                delay = compute_backoff_delay(
                    attempt,
                    self._config.retry_backoff_seconds,
                    self._config.max_retry_delay_seconds,
                )
                self._private_rate_limiter.penalize(delay)
                if attempt + 1 < attempts:
                    continue
                break
            except _KrakenTransientError as exc:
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

        raise ExchangeAPIError(f"Kraken POST {path} failed after {attempts} attempts: {last_error_msg}")

    # Metadata discovery & pair mapping

    def _fetch_assets_metadata(self) -> dict[str, dict[str, Any]]:
        result = self._public_get("/0/public/Assets")
        if not isinstance(result, dict):
            raise ExchangeAPIError(
                f"Expected dict from /0/public/Assets, got {type(result).__name__}"
            )
        parsed: dict[str, dict[str, Any]] = {}
        for asset_key, info in result.items():
            if not isinstance(info, dict):
                raise ExchangeAPIError(
                    f"Expected dict entry in /0/public/Assets for {asset_key!r}"
                )
            parsed[str(asset_key)] = info
        self._assets_cache = parsed
        return parsed

    def _rebuild_pair_indexes(self, pairs_raw: dict[str, dict[str, Any]]) -> None:
        canonical_to_key: dict[str, str] = {}
        kraken_to_canonical: dict[str, str] = {}

        for pair_key, info in pairs_raw.items():
            if pair_key.endswith(".d"):
                continue
            base_raw = info.get("base")
            quote_raw = info.get("quote")
            base_norm = (
                normalize_kraken_asset(str(base_raw), assets_meta=self._assets_cache)
                if base_raw
                else None
            )
            quote_norm = (
                normalize_kraken_asset(str(quote_raw), assets_meta=self._assets_cache)
                if quote_raw
                else None
            )
            if not base_norm or not quote_norm:
                wsname = info.get("wsname")
                if isinstance(wsname, str) and "/" in wsname:
                    ws_base, ws_quote = wsname.split("/", 1)
                    base_norm = normalize_kraken_asset(ws_base)
                    quote_norm = normalize_kraken_asset(ws_quote)
            if not base_norm or not quote_norm:
                continue

            canonical = f"{base_norm}_{quote_norm}"
            canonical_to_key.setdefault(canonical, pair_key)
            kraken_to_canonical[pair_key.upper()] = canonical
            altname = info.get("altname")
            if isinstance(altname, str) and altname.strip():
                kraken_to_canonical[altname.strip().upper()] = canonical
            wsname = info.get("wsname")
            if isinstance(wsname, str) and wsname.strip():
                kraken_to_canonical[wsname.strip().upper()] = canonical
                kraken_to_canonical[wsname.strip().upper().replace("/", "")] = canonical

        self._canonical_to_pair_key = canonical_to_key
        self._kraken_name_to_canonical = kraken_to_canonical

    def _fetch_asset_pairs_metadata(self, symbols: Sequence[str] | None = None) -> dict[str, dict[str, Any]]:
        params: dict[str, Any] | None = None
        if symbols and self._canonical_to_pair_key:
            mapped = [self._canonical_to_pair_key[s] for s in symbols if s in self._canonical_to_pair_key]
            if len(mapped) == len(symbols):
                params = {"pair": ",".join(mapped)}

        result = self._public_get("/0/public/AssetPairs", params=params)
        if not isinstance(result, dict):
            raise ExchangeAPIError(
                f"Expected dict from /0/public/AssetPairs, got {type(result).__name__}"
            )
        parsed: dict[str, dict[str, Any]] = {}
        for pair_key, info in result.items():
            if not isinstance(info, dict):
                raise ExchangeAPIError(
                    f"Expected dict entry in /0/public/AssetPairs for {pair_key!r}"
                )
            parsed[str(pair_key)] = info

        if params is None or self._asset_pairs_cache is None:
            self._asset_pairs_cache = parsed
        else:
            self._asset_pairs_cache.update(parsed)
        self._rebuild_pair_indexes(self._asset_pairs_cache)
        return self._asset_pairs_cache

    def _ensure_pair_metadata(self) -> None:
        if self._asset_pairs_cache is None:
            self._fetch_asset_pairs_metadata()

    def _resolve_pair_key(self, symbol: str) -> str:
        norm_symbol = symbol.strip().upper()
        self._ensure_pair_metadata()
        pair_key = self._canonical_to_pair_key.get(norm_symbol)
        if not pair_key:
            # Refresh once in case cache was partial.
            self._fetch_asset_pairs_metadata()
            pair_key = self._canonical_to_pair_key.get(norm_symbol)
        if not pair_key:
            raise ExchangeAPIError(f"Symbol {symbol!r} not found in Kraken /0/public/AssetPairs")
        return pair_key

    def _canonical_symbol_from_kraken_pair(self, kraken_pair: str) -> str:
        norm = kraken_pair.strip().upper()
        if norm in self._kraken_name_to_canonical:
            return self._kraken_name_to_canonical[norm]
        self._ensure_pair_metadata()
        if norm in self._kraken_name_to_canonical:
            return self._kraken_name_to_canonical[norm]
        if "/" in norm:
            b, q = norm.split("/", 1)
            b_norm = normalize_kraken_asset(b, assets_meta=self._assets_cache) or b
            q_norm = normalize_kraken_asset(q, assets_meta=self._assets_cache) or q
            return f"{b_norm}_{q_norm}"
        quote = self._config.quote_currency.upper()
        if norm.endswith(quote) and len(norm) > len(quote):
            base_raw = norm[: -len(quote)]
            base_norm = normalize_kraken_asset(base_raw, assets_meta=self._assets_cache) or base_raw
            return f"{base_norm}_{quote}"
        return norm

    # Public market data methods

    def get_system_status(self) -> str:
        """Fetch Kraken exchange system status ('online', 'maintenance', 'cancel_only', 'post_only')."""
        result = self._public_get("/0/public/SystemStatus")
        if not isinstance(result, dict):
            raise ExchangeAPIError(
                f"Expected dict from /0/public/SystemStatus, got {type(result).__name__}"
            )
        return _req_nonempty_str_field(result, "status", "/0/public/SystemStatus").lower()

    def get_market_rules(self, symbols: Sequence[str]) -> dict[str, MarketRules]:
        """Fetch precision and minimum order rules for requested symbols."""
        sys_status = self.get_system_status()
        pairs_map = self._fetch_asset_pairs_metadata(symbols)

        rules: dict[str, MarketRules] = {}
        missing: list[str] = []
        for symbol in symbols:
            norm_symbol = symbol.strip().upper()
            pair_key = self._canonical_to_pair_key.get(norm_symbol)
            if not pair_key or pair_key not in pairs_map:
                missing.append(symbol)
                continue
            item = pairs_map[pair_key]
            for req_key in ("pair_decimals", "lot_decimals", "ordermin", "costmin", "status"):
                if req_key not in item:
                    raise ExchangeAPIError(
                        f"Missing {req_key!r} in Kraken /0/public/AssetPairs for {symbol} ({pair_key})"
                    )
            base_asset, quote_asset = split_symbol(norm_symbol, self._config.quote_currency)
            pair_status = _req_nonempty_str_field(item, "status", f"/0/public/AssetPairs/{pair_key}").lower()
            is_online = sys_status == "online" and pair_status in _NON_DEGRADED_PAIR_STATUSES
            state = "NORMAL" if is_online else (pair_status.upper() if sys_status == "online" else sys_status.upper())

            rules[symbol] = MarketRules(
                symbol=symbol,
                base_asset=base_asset,
                quote_asset=quote_asset,
                price_scale=int(item["pair_decimals"]),
                quantity_scale=int(item["lot_decimals"]),
                min_amount=_to_decimal(item["costmin"], f"{symbol}.costmin"),
                min_quantity=_to_decimal(item["ordermin"], f"{symbol}.ordermin"),
                state=state,
            )

        if missing:
            raise ExchangeAPIError(f"Symbols not found in Kraken /0/public/AssetPairs: {missing}")
        return rules

    def get_currency_health(self, assets: Sequence[str]) -> dict[str, CurrencyHealth]:
        """Fetch operational deposit/withdrawal/trading flags from /0/public/Assets."""
        sys_status = self.get_system_status()
        assets_map = self._fetch_assets_metadata()
        target_set = {a.strip().upper() for a in assets}

        health: dict[str, CurrencyHealth] = {}
        for raw_key, item in assets_map.items():
            norm = normalize_kraken_asset(raw_key, assets_meta=assets_map)
            if not norm or norm not in target_set:
                continue
            if "status" not in item:
                raise ExchangeAPIError(f"Missing 'status' field in /0/public/Assets for {raw_key}")
            raw_status = _req_nonempty_str_field(item, "status", f"/0/public/Assets/{raw_key}").lower()
            deposit_ok = raw_status in {"enabled", "deposit_only"}
            withdraw_ok = raw_status in {"enabled", "withdrawal_only"}
            trading_ok = (sys_status == "online") and (
                raw_status in {"enabled", "funding_temporarily_disabled"}
            )
            state = "NORMAL" if trading_ok else (raw_status.upper() if sys_status == "online" else sys_status.upper())
            health[norm] = CurrencyHealth(
                asset=norm,
                deposit_enabled=deposit_ok,
                withdrawal_enabled=withdraw_ok,
                trading_enabled=trading_ok,
                state=state,
            )

        missing = [a for a in assets if a.strip().upper() not in health]
        if missing:
            raise ExchangeAPIError(f"Assets not found in Kraken /0/public/Assets: {missing}")
        return health

    def get_candles(
        self,
        symbol: str,
        interval: str,
        limit: int,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> list[Candle]:
        """Fetch closed OHLCV candles ordered ascending by open_time_ms via /0/public/OHLC."""
        if interval not in KRAKEN_INTERVAL_MINUTES:
            raise ExchangeAPIError(f"Unsupported Kraken candle interval: {interval!r}")
        interval_sec = KRAKEN_CANDLE_INTERVAL_SECONDS[interval]
        pair_key = self._resolve_pair_key(symbol)

        params: dict[str, Any] = {
            "pair": pair_key,
            "interval": KRAKEN_INTERVAL_MINUTES[interval],
        }
        if start_time_ms is not None:
            params["since"] = start_time_ms // 1000

        result = self._public_get("/0/public/OHLC", params=params)
        if not isinstance(result, dict):
            raise ExchangeAPIError(f"Expected dict from /0/public/OHLC for {symbol}")
        if "last" not in result:
            raise ExchangeAPIError(f"Missing 'last' timestamp in /0/public/OHLC for {symbol}")
        last_committed_sec = int(result["last"])

        rows: list[Any] | None = None
        for k, v in result.items():
            if k != "last" and isinstance(v, list):
                rows = v
                break
        if rows is None:
            raise ExchangeAPIError(f"Missing candle array in /0/public/OHLC for {symbol}")

        candles: list[Candle] = []
        for row in rows:
            if not isinstance(row, Sequence) or len(row) < 8:
                raise ExchangeAPIError(f"Unexpected Kraken OHLC row in {symbol}: {row!r}")
            # Kraken appends the live uncommitted bar after 'last'; exclude open_sec > last.
            if int(row[0]) > last_committed_sec:
                continue
            candle = parse_kraken_ohlc(row, interval_sec)
            if start_time_ms is not None and candle.open_time_ms < start_time_ms:
                continue
            if end_time_ms is not None and candle.close_time_ms > end_time_ms:
                continue
            candles.append(candle)

        candles.sort(key=lambda c: c.open_time_ms)
        if limit > 0 and len(candles) > limit:
            return candles[-limit:]
        return candles

    def get_trades_page(
        self,
        symbol: str,
        *,
        since_ns: str | None = None,
    ) -> tuple[list[TradeTick], str]:
        """Fetch one forward page (up to 1000 trades) from /0/public/Trades."""
        pair_key = self._resolve_pair_key(symbol)
        params: dict[str, Any] = {"pair": pair_key}
        if since_ns is not None:
            params["since"] = since_ns

        result = self._public_get("/0/public/Trades", params=params)
        if not isinstance(result, dict):
            raise ExchangeAPIError(f"Expected dict from /0/public/Trades for {symbol}")
        if "last" not in result:
            raise ExchangeAPIError(f"Missing 'last' cursor in /0/public/Trades for {symbol}")
        next_last = str(result["last"])

        rows: list[Any] | None = None
        for k, v in result.items():
            if k != "last" and isinstance(v, list):
                rows = v
                break
        if rows is None:
            raise ExchangeAPIError(f"Missing trades array in /0/public/Trades for {symbol}")

        ticks: list[TradeTick] = []
        for row in rows:
            if not isinstance(row, Sequence) or len(row) < 4:
                raise ExchangeAPIError(f"Unexpected Kraken trade row for {symbol}: {row!r}")
            ticks.append(
                TradeTick(
                    price=_to_decimal(row[0], "trade.price"),
                    volume=_to_decimal(row[1], "trade.volume"),
                    time_ms=int(_to_decimal(row[2], "trade.time") * Decimal("1000")),
                    side=str(row[3]).lower(),
                )
            )
        return ticks, next_last

    def get_orderbook_top(self, symbol: str) -> OrderBookTop:
        """Fetch best bid, best ask, and top-of-book depth via /0/public/Depth."""
        pair_key = self._resolve_pair_key(symbol)
        result = self._public_get(
            "/0/public/Depth",
            params={"pair": pair_key, "count": self._config.orderbook_depth_limit},
        )
        if not isinstance(result, dict):
            raise ExchangeAPIError(f"Expected dict from /0/public/Depth for {symbol}")

        book_obj: dict[str, Any] | None = None
        for val in result.values():
            if isinstance(val, dict):
                book_obj = val
                break
        if book_obj is None:
            raise ExchangeAPIError(f"Missing pair book object in /0/public/Depth for {symbol}")

        bids = book_obj.get("bids") or []
        asks = book_obj.get("asks") or []
        if not bids or not asks or len(bids[0]) < 3 or len(asks[0]) < 3:
            raise ExchangeAPIError(f"Empty order book returned for {symbol}")

        ts_sec = max(int(bids[0][2]), int(asks[0][2]))
        return OrderBookTop(
            symbol=symbol,
            best_bid=_to_decimal(bids[0][0], "best_bid"),
            best_bid_size=_to_decimal(bids[0][1], "best_bid_size"),
            best_ask=_to_decimal(asks[0][0], "best_ask"),
            best_ask_size=_to_decimal(asks[0][1], "best_ask_size"),
            timestamp_ms=ts_sec * 1000,
        )

    # Private account & execution methods

    def get_balances(self) -> dict[str, Balance]:
        """Fetch extended spot balances via POST /0/private/BalanceEx."""
        result = self._private_post("/0/private/BalanceEx", is_write=False)
        if not isinstance(result, dict):
            raise ExchangeAPIError(
                f"Expected dict from /0/private/BalanceEx, got {type(result).__name__}"
            )

        balances: dict[str, Balance] = {}
        for raw_asset, entry in result.items():
            norm_asset = normalize_kraken_asset(str(raw_asset), assets_meta=self._assets_cache)
            if not norm_asset:
                continue
            if not isinstance(entry, dict):
                raise ExchangeAPIError(
                    f"Expected dict entry in /0/private/BalanceEx for {raw_asset!r}"
                )
            if "balance" not in entry:
                raise ExchangeAPIError(f"Missing 'balance' field in BalanceEx for {raw_asset}")
            total_bal = _to_decimal(entry["balance"], f"{norm_asset}.balance")
            credit = _to_decimal(entry.get("credit", "0") or "0", f"{norm_asset}.credit")
            credit_used = _to_decimal(entry.get("credit_used", "0") or "0", f"{norm_asset}.credit_used")
            hold_trade = _to_decimal(entry.get("hold_trade", "0") or "0", f"{norm_asset}.hold_trade")
            available = max(Decimal("0"), total_bal + credit - credit_used - hold_trade)

            if norm_asset in balances:
                prev = balances[norm_asset]
                balances[norm_asset] = Balance(
                    asset=norm_asset,
                    available=prev.available + available,
                    held=prev.held + hold_trade,
                )
            else:
                balances[norm_asset] = Balance(
                    asset=norm_asset,
                    available=available,
                    held=hold_trade,
                )
        return balances

    def get_wallet_activity(self, start_time_ms: int, end_time_ms: int) -> list[WalletActivity]:
        """Fetch external deposits and withdrawals via POST /0/private/Ledgers."""
        start_sec = start_time_ms // 1000
        end_sec = end_time_ms // 1000
        activities: list[WalletActivity] = []
        seen_keys: set[tuple[str, str, str]] = set()

        for ledger_type, activity_type in (("deposit", "DEPOSIT"), ("withdrawal", "WITHDRAWAL")):
            ofs = 0
            while True:
                result = self._private_post(
                    "/0/private/Ledgers",
                    data={
                        "type": ledger_type,
                        "start": start_sec,
                        "end": end_sec,
                        "ofs": ofs,
                    },
                    is_write=False,
                    token_cost=2.0,
                )
                if not isinstance(result, dict):
                    raise ExchangeAPIError(
                        f"Expected dict from /0/private/Ledgers, got {type(result).__name__}"
                    )
                ledger_map = result.get("ledger")
                if not isinstance(ledger_map, dict):
                    raise ExchangeAPIError("Missing 'ledger' dict in /0/private/Ledgers response")
                if not ledger_map:
                    break

                for ledger_id, item in ledger_map.items():
                    if not isinstance(item, dict):
                        raise ExchangeAPIError(
                            f"Expected dict item in /0/private/Ledgers for {ledger_id!r}"
                        )
                    raw_asset = _req_nonempty_str_field(item, "asset", f"/0/private/Ledgers/{ledger_id}")
                    norm_asset = normalize_kraken_asset(raw_asset, assets_meta=self._assets_cache)
                    if not norm_asset:
                        continue
                    if "amount" not in item or "time" not in item:
                        raise ExchangeAPIError(
                            f"Missing 'amount'/'time' in /0/private/Ledgers/{ledger_id}"
                        )
                    tx_id = str(item.get("refid") or ledger_id).strip()
                    if not tx_id:
                        raise ExchangeAPIError(f"Empty ledger id for {ledger_id}")
                    dedup_key = (tx_id, activity_type, norm_asset)
                    if dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)

                    amount = abs(_to_decimal(item["amount"], f"ledger.{tx_id}.amount"))
                    ts_ms = int(_to_decimal(item["time"], f"ledger.{tx_id}.time") * Decimal("1000"))
                    activities.append(
                        WalletActivity(
                            tx_id=tx_id,
                            activity_type=activity_type,
                            asset=norm_asset,
                            amount=amount,
                            status="COMPLETED",
                            timestamp_ms=ts_ms,
                        )
                    )

                total_count = int(result.get("count", len(ledger_map)))
                ofs += len(ledger_map)
                if ofs >= total_count or len(ledger_map) < _LEDGER_PAGE_SIZE:
                    break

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
        result = self._private_post(
            "/0/private/QueryOrders",
            data={"txid": order_id},
            is_write=False,
        )
        if not isinstance(result, dict) or order_id not in result:
            raise ExchangeAPIError(f"Order {order_id!r} missing in /0/private/QueryOrders response")
        details = result[order_id]
        if not isinstance(details, dict):
            raise ExchangeAPIError(f"Expected dict order details for {order_id}")

        for req_key in ("status", "vol_exec", "cost", "fee", "price"):
            if req_key not in details:
                raise ExchangeAPIError(f"Missing {req_key!r} in QueryOrders for {order_id}")

        raw_status = _req_nonempty_str_field(details, "status", f"QueryOrders/{order_id}").lower()
        filled_qty = _to_decimal(details["vol_exec"], "vol_exec")
        cost = _to_decimal(details["cost"], "cost")
        fee = _to_decimal(details["fee"], "fee")
        raw_price = _to_decimal(details["price"], "price")
        avg_price = (
            raw_price
            if raw_price > Decimal("0")
            else (cost / filled_qty if filled_qty > Decimal("0") else Decimal("0"))
        )

        if raw_status == "closed":
            norm_status = "FILLED" if filled_qty > Decimal("0") else "CANCELED"
        elif raw_status == "canceled":
            norm_status = "PARTIALLY_FILLED" if filled_qty > Decimal("0") else "CANCELED"
        elif raw_status == "expired":
            norm_status = "PARTIALLY_FILLED" if filled_qty > Decimal("0") else "EXPIRED"
        else:
            norm_status = raw_status.upper()

        oflags = {f.strip().lower() for f in str(details.get("oflags") or "").split(",") if f.strip()}
        base_asset, quote_asset = split_symbol(symbol, self._config.quote_currency)
        fee_currency = base_asset if "fcib" in oflags else quote_asset

        descr = details.get("descr") or {}
        resolved_side = str(descr.get("type") or side).upper()
        resolved_cid = str(details.get("cl_ord_id") or client_order_id)

        return OrderFill(
            order_id=order_id,
            client_order_id=resolved_cid,
            symbol=symbol,
            side=resolved_side,
            filled_qty=filled_qty,
            avg_price=avg_price,
            fee=fee,
            fee_currency=fee_currency,
            status=norm_status,
        )

    def place_ioc_limit_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        limit_price: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Submit a marketable LIMIT IOC order via POST /0/private/AddOrder."""
        norm_side = validate_order_side(side)
        pair_key = self._resolve_pair_key(symbol)
        result = self._private_post(
            "/0/private/AddOrder",
            data={
                "pair": pair_key,
                "type": norm_side.lower(),
                "ordertype": "limit",
                "timeinforce": "IOC",
                "volume": str(quantity),
                "price": str(limit_price),
                "oflags": "fciq",
                "cl_ord_id": client_order_id,
            },
            is_write=True,
            allow_transient_retry=False,
        )
        txids = (result or {}).get("txid") if isinstance(result, dict) else None
        if not isinstance(txids, list) or not txids:
            raise ExchangeAPIError(f"Missing txid in AddOrder LIMIT IOC response: {result!r}")
        order_id = str(txids[0])
        return self._fetch_order_fill(order_id, symbol=symbol, side=norm_side, client_order_id=client_order_id)

    def place_market_order(
        self,
        symbol: str,
        side: str,
        quantity: Decimal,
        client_order_id: str,
    ) -> OrderFill:
        """Submit an urgent MARKET order (BUY uses quote amount via viqc; SELL uses base quantity)."""
        norm_side = validate_order_side(side)
        pair_key = self._resolve_pair_key(symbol)
        oflags = "viqc,fciq" if norm_side == "BUY" else "fciq"
        result = self._private_post(
            "/0/private/AddOrder",
            data={
                "pair": pair_key,
                "type": norm_side.lower(),
                "ordertype": "market",
                "volume": str(quantity),
                "oflags": oflags,
                "cl_ord_id": client_order_id,
            },
            is_write=True,
            allow_transient_retry=False,
        )
        txids = (result or {}).get("txid") if isinstance(result, dict) else None
        if not isinstance(txids, list) or not txids:
            raise ExchangeAPIError(f"Missing txid in AddOrder MARKET response: {result!r}")
        order_id = str(txids[0])
        return self._fetch_order_fill(order_id, symbol=symbol, side=norm_side, client_order_id=client_order_id)

    def _parse_stop_order(
        self,
        order_id: str,
        item: dict[str, Any],
        *,
        fallback_symbol: str = "",
        fallback_side: str = "",
    ) -> StopOrder:
        raw_status = _req_nonempty_str_field(item, "status", f"QueryOrders/{order_id}").lower()
        descr = item.get("descr")
        if not isinstance(descr, dict):
            raise ExchangeAPIError(f"Missing 'descr' in Kraken order {order_id}")

        raw_pair = str(descr.get("pair") or "")
        symbol = self._canonical_symbol_from_kraken_pair(raw_pair) if raw_pair else fallback_symbol
        side = str(descr.get("type") or fallback_side).upper()

        stop_price_raw = item.get("stopprice")
        if stop_price_raw in (None, "", "0", "0.0", "0.00000", 0):
            stop_price_raw = descr.get("price")
        if stop_price_raw in (None, ""):
            raise ExchangeAPIError(f"Missing stop trigger price in Kraken order {order_id}")
        stop_price = _to_decimal(stop_price_raw, f"stop.{order_id}.stop_price")

        vol_exec = _to_decimal(item.get("vol_exec", "0") or "0", f"stop.{order_id}.vol_exec")
        vol = _to_decimal(item.get("vol", "0") or "0", f"stop.{order_id}.vol")
        quantity = vol_exec if (raw_status == "closed" and vol_exec > Decimal("0")) else vol

        if raw_status in {"pending", "open"}:
            state = "PENDING"
        elif raw_status == "closed":
            state = "TRIGGERED" if vol_exec > Decimal("0") else "CANCELED"
        elif raw_status in {"canceled", "expired"}:
            state = "CANCELED"
        else:
            state = raw_status.upper()

        fill_price: Decimal | None = None
        if state == "TRIGGERED":
            raw_fill_px = _to_decimal(item.get("price", "0") or "0", f"stop.{order_id}.price")
            if raw_fill_px > Decimal("0"):
                fill_price = raw_fill_px
            else:
                cost = _to_decimal(item.get("cost", "0") or "0", f"stop.{order_id}.cost")
                if vol_exec > Decimal("0") and cost > Decimal("0"):
                    fill_price = cost / vol_exec

        fee_raw = item.get("fee")
        fee_usdt = _to_decimal(fee_raw, f"stop.{order_id}.fee") if fee_raw not in (None, "") else None

        return StopOrder(
            smart_order_id=order_id,
            client_order_id=str(item.get("cl_ord_id") or ""),
            symbol=symbol,
            side=side,
            quantity=quantity,
            stop_price=stop_price,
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
        """Create a protective stop-loss order via POST /0/private/AddOrder."""
        norm_side = validate_order_side(side)
        pair_key = self._resolve_pair_key(symbol)
        result = self._private_post(
            "/0/private/AddOrder",
            data={
                "pair": pair_key,
                "type": norm_side.lower(),
                "ordertype": "stop-loss",
                "volume": str(quantity),
                "price": str(stop_price),
                "timeinforce": "GTC",
                "oflags": "fciq",
                "cl_ord_id": client_order_id,
            },
            is_write=True,
            allow_transient_retry=False,
        )
        txids = (result or {}).get("txid") if isinstance(result, dict) else None
        if not isinstance(txids, list) or not txids:
            raise ExchangeAPIError(f"Missing txid in AddOrder stop-loss response: {result!r}")
        order_id = str(txids[0])
        return StopOrder(
            smart_order_id=order_id,
            client_order_id=client_order_id,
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
        """Atomically amend an existing stop-loss trigger_price in-place via AmendOrder."""
        result = self._private_post(
            "/0/private/AmendOrder",
            data={
                "txid": smart_order_id,
                "trigger_price": str(new_stop_price),
            },
            is_write=True,
            allow_transient_retry=False,
        )
        if not isinstance(result, dict) or not str(result.get("amend_id") or "").strip():
            raise ExchangeAPIError(f"Missing amend_id in AmendOrder response: {result!r}")
        # Kraken AmendOrder updates in-place and retains the original txid.
        return StopOrder(
            smart_order_id=smart_order_id,
            client_order_id=client_order_id,
            symbol="",
            side="SELL",
            quantity=Decimal("0"),
            stop_price=new_stop_price,
            state="PENDING",
        )

    def cancel_stop_order(self, smart_order_id: str) -> None:
        """Cancel a single protective stop-loss order via POST /0/private/CancelOrder."""
        self._private_post(
            "/0/private/CancelOrder",
            data={"txid": smart_order_id},
            is_write=True,
            allow_transient_retry=True,
            allow_unknown_order_none=True,
        )

    def _list_open_orders_raw(self) -> dict[str, dict[str, Any]]:
        result = self._private_post("/0/private/OpenOrders", is_write=False)
        if not isinstance(result, dict):
            raise ExchangeAPIError(f"Expected dict from /0/private/OpenOrders, got {type(result).__name__}")
        open_map = result.get("open")
        if not isinstance(open_map, dict):
            raise ExchangeAPIError("Missing 'open' dict in /0/private/OpenOrders response")
        return open_map

    def _cancel_order_ids(self, order_ids: list[str]) -> None:
        if not order_ids:
            return
        if len(order_ids) == 1:
            self._private_post(
                "/0/private/CancelOrder",
                data={"txid": order_ids[0]},
                is_write=True,
                allow_transient_retry=True,
                allow_unknown_order_none=True,
            )
            return
        for idx in range(0, len(order_ids), _CANCEL_BATCH_SIZE):
            chunk = order_ids[idx : idx + _CANCEL_BATCH_SIZE]
            self._private_post(
                "/0/private/CancelOrderBatch",
                data={"orders": chunk},
                is_write=True,
                use_json=True,
                allow_transient_retry=True,
            )

    def _filter_open_order_ids(
        self,
        *,
        include_stops: bool,
        symbols: Sequence[str] | None = None,
    ) -> list[str]:
        open_map = self._list_open_orders_raw()
        target_symbols = {s.strip().upper() for s in symbols} if symbols else None
        selected: list[str] = []
        for order_id, item in open_map.items():
            if not isinstance(item, dict):
                continue
            descr = item.get("descr") or {}
            ordertype = str(descr.get("ordertype") or "").lower()
            is_stop = ordertype in _STOP_ORDER_TYPES
            if is_stop != include_stops:
                continue
            if target_symbols is not None:
                raw_pair = str(descr.get("pair") or "")
                canonical = self._canonical_symbol_from_kraken_pair(raw_pair)
                if canonical not in target_symbols:
                    continue
            selected.append(str(order_id))
        return selected

    def cancel_all_open_orders(self, symbols: Sequence[str] | None = None) -> None:
        """Cancel resting non-stop orders while keeping protective stop-loss orders intact."""
        if not self._allow_private_writes:
            raise PrivateWriteBlockedError(
                "Private write cancel_all_open_orders blocked while allow_private_writes is disabled."
            )
        order_ids = self._filter_open_order_ids(include_stops=False, symbols=symbols)
        self._cancel_order_ids(order_ids)

    def cancel_all_stop_orders(self, symbols: Sequence[str] | None = None) -> None:
        """Cancel all resting protective stop-loss orders (used during /flatten)."""
        if not self._allow_private_writes:
            raise PrivateWriteBlockedError(
                "Private write cancel_all_stop_orders blocked while allow_private_writes is disabled."
            )
        order_ids = self._filter_open_order_ids(include_stops=True, symbols=symbols)
        self._cancel_order_ids(order_ids)

    def list_open_stop_orders(self) -> list[StopOrder]:
        """List currently active stop-loss orders via POST /0/private/OpenOrders."""
        open_map = self._list_open_orders_raw()
        stops: list[StopOrder] = []
        for order_id, item in open_map.items():
            if not isinstance(item, dict):
                raise ExchangeAPIError(f"Expected dict order entry in OpenOrders for {order_id!r}")
            descr = item.get("descr")
            if not isinstance(descr, dict):
                raise ExchangeAPIError(f"Missing 'descr' in OpenOrders entry {order_id!r}")
            ordertype = str(descr.get("ordertype") or "").lower()
            if ordertype not in _STOP_ORDER_TYPES:
                continue
            stops.append(self._parse_stop_order(str(order_id), item))
        return stops

    def get_stop_order(self, smart_order_id: str) -> StopOrder | None:
        """Fetch a single stop-loss order via POST /0/private/QueryOrders."""
        result = self._private_post(
            "/0/private/QueryOrders",
            data={"txid": smart_order_id},
            is_write=False,
            allow_unknown_order_none=True,
        )
        if result is None:
            return None
        if not isinstance(result, dict):
            raise ExchangeAPIError(
                f"Expected dict from /0/private/QueryOrders, got {type(result).__name__}"
            )
        if smart_order_id not in result:
            return None
        item = result[smart_order_id]
        if not isinstance(item, dict):
            raise ExchangeAPIError(f"Unexpected response from QueryOrders for {smart_order_id}")
        return self._parse_stop_order(smart_order_id, item)
