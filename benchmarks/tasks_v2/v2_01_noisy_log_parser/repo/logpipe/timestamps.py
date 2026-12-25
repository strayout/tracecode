"""ISO-8601 timestamp parsing and UTC conversion utilities."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

ISO_TS_RE = re.compile(
    r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"[T ](?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    r"(?:\.(?P<frac>\d{1,6}))?"
    r"(?P<tz>Z|z|[+-]\d{2}:?\d{2})?$"
)


def parse_iso_timestamp(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string and normalize it to timezone-aware UTC."""
    text = value.strip()
    match = ISO_TS_RE.match(text)
    if not match:
        raise ValueError(f"Unsupported ISO-8601 timestamp: {value!r}")

    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    second = int(match.group("second"))

    frac = match.group("frac") or ""
    microsecond = int(frac.ljust(6, "0")) if frac else 0

    tz_text = match.group("tz") or "Z"
    naive_dt = datetime(year, month, day, hour, minute, second, microsecond)

    if tz_text in ("Z", "z"):
        return naive_dt.replace(tzinfo=timezone.utc)

    sign = 1 if tz_text[0] == "+" else -1
    digits = tz_text[1:].replace(":", "")
    tz_hours = int(digits[:2])
    tz_minutes = int(digits[2:4])
    if tz_hours > 23 or tz_minutes > 59:
        raise ValueError(f"Invalid timezone offset in timestamp: {value!r}")

    offset_delta = timedelta(seconds=sign * (tz_hours * 3600 + tz_minutes * 60))
    utc_dt = (naive_dt + offset_delta).replace(tzinfo=timezone.utc)
    return utc_dt


def to_epoch_ms(dt: datetime) -> int:
    """Convert a datetime to integer UTC epoch milliseconds."""
    if dt.tzinfo is None:
        utc_dt = dt.replace(tzinfo=timezone.utc)
    else:
        utc_dt = dt.astimezone(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = utc_dt - epoch
    return (delta.days * 86_400 + delta.seconds) * 1000 + delta.microseconds // 1000


def format_utc_iso(dt: datetime) -> str:
    """Format a datetime as canonical UTC ISO-8601 with trailing Z."""
    utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    if utc_dt.microsecond:
        ms = utc_dt.microsecond // 1000
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{ms:03d}Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
