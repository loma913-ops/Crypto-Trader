"""Reusable thread-safe token-bucket rate limiter and Retry-After header parser."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import threading
import time
from typing import Callable


def parse_retry_after(
    header_value: str | None,
    *,
    now_utc: datetime | None = None,
) -> float | None:
    """Parse an HTTP Retry-After header (delta-seconds or HTTP-date) into delay seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None

    try:
        seconds = float(raw)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        target_dt = parsedate_to_datetime(raw)
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=timezone.utc)
        ref = now_utc or datetime.now(tz=timezone.utc)
        return max(0.0, (target_dt - ref).total_seconds())
    except (TypeError, ValueError):
        return None


def compute_backoff_delay(
    attempt: int,
    retry_backoff_seconds: float,
    max_retry_delay_seconds: float,
    *,
    retry_after_seconds: float | None = None,
) -> float:
    """Compute capped exponential retry delay, respecting Retry-After when present."""
    backoff = retry_backoff_seconds * (2**attempt)
    candidate = max(backoff, retry_after_seconds) if retry_after_seconds is not None else backoff
    return min(max_retry_delay_seconds, max(0.0, candidate))


class TokenBucketRateLimiter:
    """Proactive token-bucket limiter with server-driven cooldown support."""

    def __init__(
        self,
        requests_per_second: float,
        burst: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if requests_per_second <= 0:
            raise ValueError(f"requests_per_second must be > 0, got {requests_per_second}")
        if burst < 1:
            raise ValueError(f"burst must be >= 1, got {burst}")

        self._rate = float(requests_per_second)
        self._capacity = float(burst)
        self._tokens = float(burst)
        self._clock = clock
        self._sleeper = sleeper
        self._last_refill = clock()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def _refill_locked(self, now: float) -> None:
        elapsed = max(0.0, now - self._last_refill)
        self._tokens = min(self._capacity, self._tokens + (elapsed * self._rate))
        self._last_refill = now

    def acquire(self, tokens: float = 1.0) -> float:
        """Block until `tokens` are available and any server cooldown has elapsed; return wait seconds."""
        if tokens <= 0:
            raise ValueError(f"tokens must be > 0, got {tokens}")
        if tokens > self._capacity:
            raise ValueError(f"Requested {tokens} tokens exceeds bucket capacity {self._capacity}")

        total_waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._refill_locked(now)

                cooldown_wait = max(0.0, self._blocked_until - now)
                if cooldown_wait > 0.0:
                    wait_s = cooldown_wait
                elif self._tokens >= tokens:
                    self._tokens -= tokens
                    return total_waited
                else:
                    deficit = tokens - self._tokens
                    wait_s = deficit / self._rate

            if wait_s > 0.0:
                self._sleeper(wait_s)
                total_waited += wait_s

    def penalize(self, cooldown_seconds: float) -> None:
        """Enforce a server-mandated cooldown (e.g., from HTTP 429 Retry-After) and drain tokens."""
        if cooldown_seconds <= 0:
            return
        with self._lock:
            now = self._clock()
            self._tokens = 0.0
            self._last_refill = now
            self._blocked_until = max(self._blocked_until, now + cooldown_seconds)
