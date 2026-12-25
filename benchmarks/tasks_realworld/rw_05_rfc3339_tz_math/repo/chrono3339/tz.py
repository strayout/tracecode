"""DST-safe timezone conversion and fold/gap inspection helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _coerce_tz(tz: str | ZoneInfo | timezone) -> ZoneInfo | timezone:
    if isinstance(tz, str):
        return ZoneInfo(tz)
    return tz


def to_utc(dt: datetime) -> datetime:
    """Convert a timezone-aware datetime to UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("to_utc requires a timezone-aware datetime")
    return dt.astimezone(timezone.utc)


def convert_tz(dt: datetime, target_tz: str | ZoneInfo | timezone) -> datetime:
    """Convert a timezone-aware datetime to another timezone."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("convert_tz requires a timezone-aware datetime")
    return dt.astimezone(_coerce_tz(target_tz))


def is_ambiguous(dt: datetime, tz: str | ZoneInfo | timezone) -> bool:
    """Return True if the wall-clock time occurs twice during a DST fall-back."""
    zone = _coerce_tz(tz)
    dt0 = dt.replace(tzinfo=zone, fold=0)
    dt1 = dt.replace(tzinfo=zone, fold=1)
    return dt0.utcoffset() != dt1.utcoffset()


def is_imaginary(dt: datetime, tz: str | ZoneInfo | timezone) -> bool:
    """Return True if the wall-clock time is skipped during a DST spring-forward."""
    zone = _coerce_tz(tz)
    local = dt.replace(tzinfo=zone)
    roundtrip = local.astimezone(timezone.utc).astimezone(zone)
    return roundtrip.replace(tzinfo=None) != local.replace(tzinfo=None)
