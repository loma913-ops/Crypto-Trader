"""Unit tests for TokenBucketRateLimiter and Retry-After header parsing."""

from datetime import datetime, timezone
import pytest

from functions.ops.rate_limit import TokenBucketRateLimiter, parse_retry_after


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_token_bucket_burst_and_pacing() -> None:
    clock = _FakeClock()
    limiter = TokenBucketRateLimiter(
        requests_per_second=2.0,
        burst=2,
        clock=clock,
        sleeper=clock.sleep,
    )

    assert limiter.acquire() == 0.0
    assert limiter.acquire() == 0.0
    # Third request must wait 0.5s at 2 req/s
    waited = limiter.acquire()
    assert waited == pytest.approx(0.5)
    assert clock.sleeps == [pytest.approx(0.5)]


def test_token_bucket_penalize_enforces_cooldown() -> None:
    clock = _FakeClock()
    limiter = TokenBucketRateLimiter(
        requests_per_second=5.0,
        burst=5,
        clock=clock,
        sleeper=clock.sleep,
    )

    limiter.penalize(3.0)
    waited = limiter.acquire()
    assert waited == pytest.approx(3.0)
    assert clock.sleeps == [pytest.approx(3.0)]


def test_parse_retry_after_seconds_and_http_date() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("12") == 12.0
    assert parse_retry_after("2.5") == 2.5

    ref = datetime(2026, 12, 7, 21, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Mon, 07 Dec 2026 21:00:10 GMT", now_utc=ref) == 10.0
    assert parse_retry_after("invalid-header", now_utc=ref) is None
