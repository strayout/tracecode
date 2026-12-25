"""Calendar helper functions for cron matching and date advancement."""

from __future__ import annotations

import calendar
from datetime import datetime
from typing import Tuple


def is_leap_year(year: int) -> bool:
    """Return True if year is a Gregorian leap year."""
    return calendar.isleap(year)


def days_in_month(year: int, month: int) -> int:
    """Return the number of days in the given year and month (1-12)."""
    return calendar.monthrange(year, month)[1]


def cron_dow(dt: datetime) -> int:
    """Return day-of-week in standard cron numbering (0=Sunday .. 6=Saturday)."""
    return (dt.weekday() + 1) % 7


def advance_month(year: int, month: int) -> Tuple[int, int]:
    """Return (next_year, next_month) following (year, month)."""
    if month == 12:
        return year + 1, 1
    return year, month + 1
