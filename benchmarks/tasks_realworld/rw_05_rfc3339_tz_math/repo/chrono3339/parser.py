"""RFC 3339 timestamp parser and formatter."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re

from .errors import TimestampParseError

_RFC3339_RE = re.compile(
    r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"[Tt ](?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    r"(?:\.(?P<frac>\d+))?"
    r"(?P<tz>[Zz]|[+-]\d{2}:\d{2})$"
)


def _parse_offset(tz_str: str) -> timezone:
    if tz_str in ("Z", "z"):
        return timezone.utc
    sign = 1 if tz_str[0] == "+" else -1
    hours = int(tz_str[1:3])
    minutes = int(tz_str[4:6])
    if hours > 23 or minutes > 59:
        raise TimestampParseError(f"UTC offset out of range: {tz_str!r}")
    delta = timedelta(hours=sign * hours, minutes=minutes)
    return timezone(delta)


def parse_rfc3339(raw: str) -> datetime:
    """Parse an RFC 3339 timestamp into a timezone-aware datetime."""
    if not isinstance(raw, str):
        raise TimestampParseError(f"Expected string timestamp, got {type(raw).__name__}")
    text = raw.strip()
    match = _RFC3339_RE.match(text)
    if not match:
        raise TimestampParseError(f"Invalid RFC 3339 timestamp: {raw!r}")

    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    second = int(match.group("second"))
    frac = match.group("frac") or ""
    microsecond = int(frac[:6].ljust(6, "0")) if frac else 0

    tz = _parse_offset(match.group("tz"))
    try:
        return datetime(year, month, day, hour, minute, second, microsecond, tzinfo=tz)
    except ValueError as exc:
        raise TimestampParseError(f"Invalid calendar timestamp {raw!r}: {exc}") from exc


def format_rfc3339(dt: datetime, use_z: bool = True) -> str:
    """Format a timezone-aware datetime as an RFC 3339 string."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise TimestampParseError("format_rfc3339 requires a timezone-aware datetime")
    offset = dt.utcoffset()
    assert offset is not None
    base = dt.strftime("%Y-%m-%dT%H:%M:%S")
    if dt.microsecond:
        base += f".{dt.microsecond:06d}".rstrip("0")
    if offset == timedelta(0) and use_z:
        return base + "Z"
    total_seconds = int(offset.total_seconds())
    sign = "+" if total_seconds >= 0 else "-"
    total_seconds = abs(total_seconds)
    hours, rem = divmod(total_seconds, 3600)
    minutes = rem // 60
    return f"{base}{sign}{hours:02d}:{minutes:02d}"
