"""ISO 8601 duration parsing and calendar-aware date arithmetic."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re

from .errors import DurationError

_DURATION_RE = re.compile(
    r"^(?P<sign>[+-])?P"
    r"(?:(?P<years>\d+)Y)?"
    r"(?:(?P<months>\d+)M)?"
    r"(?:(?P<weeks>\d+)W)?"
    r"(?:(?P<days>\d+)D)?"
    r"(?:T"
    r"(?:(?P<hours>\d+)H)?"
    r"(?:(?P<minutes>\d+)M)?"
    r"(?:(?P<seconds>\d+)S)?"
    r")?$"
)


@dataclass(frozen=True)
class Duration:
    """Parsed ISO 8601 duration with calendar and fixed-time components."""

    years: int = 0
    months: int = 0
    days: int = 0
    hours: int = 0
    minutes: int = 0
    seconds: int = 0


def parse_duration(raw: str) -> Duration:
    """Parse an ISO 8601 duration such as P1Y2M3DT4H5M6S or -P2M."""
    if not isinstance(raw, str):
        raise DurationError(f"Expected duration string, got {type(raw).__name__}")
    text = raw.strip()
    match = _DURATION_RE.match(text)
    if not match or text in ("P", "+P", "-P", "PT", "+PT", "-PT"):
        raise DurationError(f"Invalid ISO 8601 duration: {raw!r}")
    sign = -1 if match.group("sign") == "-" else 1
    years = int(match.group("years") or 0) * sign
    months = int(match.group("months") or 0) * sign
    weeks = int(match.group("weeks") or 0) * sign
    days = (int(match.group("days") or 0) * sign) + weeks * 7
    hours = int(match.group("hours") or 0) * sign
    minutes = int(match.group("minutes") or 0) * sign
    seconds = int(match.group("seconds") or 0) * sign
    return Duration(
        years=years,
        months=months,
        days=days,
        hours=hours,
        minutes=minutes,
        seconds=seconds,
    )


def add_months(dt: datetime, months: int) -> datetime:
    """Add a signed number of calendar months to a datetime."""
    month_index = (dt.month - 1) + months
    year = dt.year + month_index // 12
    month = (month_index % 12) + 1
    return dt.replace(year=year, month=month)


def add_years(dt: datetime, years: int) -> datetime:
    """Add a signed number of calendar years to a datetime."""
    return add_months(dt, years * 12)


def add_duration(dt: datetime, duration: Duration | str) -> datetime:
    """Add an ISO 8601 duration (calendar components first, then time)."""
    dur = parse_duration(duration) if isinstance(duration, str) else duration
    total_months = dur.years * 12 + dur.months
    result = add_months(dt, total_months) if total_months else dt
    delta = timedelta(
        days=dur.days,
        hours=dur.hours,
        minutes=dur.minutes,
        seconds=dur.seconds,
    )
    if delta:
        result = result + delta
    return result


def diff_days(start: datetime, end: datetime) -> float:
    """Return elapsed days between two timezone-aware datetimes."""
    s_utc = start.astimezone(timezone.utc)
    e_utc = end.astimezone(timezone.utc)
    return (e_utc - s_utc).total_seconds() / 86400.0


def _days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]
