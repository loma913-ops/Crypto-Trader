"""Shared UTC clock and day-boundary helpers."""

from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(tz=timezone.utc)


def midnight_utc(dt: datetime) -> datetime:
    """Return 00:00:00 UTC for the calendar date of `dt`."""
    utc_dt = dt.astimezone(timezone.utc)
    return datetime(utc_dt.year, utc_dt.month, utc_dt.day, 0, 0, 0, tzinfo=timezone.utc)
