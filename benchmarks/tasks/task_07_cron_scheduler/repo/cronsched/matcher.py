"""Cron timestamp matching and next-run calculation."""

from __future__ import annotations

from datetime import datetime, timedelta

from cronsched.calendar_utils import advance_month, cron_dow, days_in_month
from cronsched.models import CronExpression


def _day_matches(expr: CronExpression, dt: datetime) -> bool:
    dom_ok = expr.day_of_month.matches(dt.day)
    dow_ok = expr.day_of_week.matches(cron_dow(dt))
    return dom_ok and dow_ok


def matches(expr: CronExpression, dt: datetime) -> bool:
    """Return True if the given datetime matches the cron expression."""
    if not expr.month.matches(dt.month):
        return False
    if not _day_matches(expr, dt):
        return False
    if not expr.hour.matches(dt.hour):
        return False
    if not expr.minute.matches(dt.minute):
        return False
    return True


def next_run(expr: CronExpression, after: datetime, max_years: int = 10) -> datetime:
    """Compute the strictly next datetime after ``after`` matching ``expr``."""
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    end_year = candidate.year + max_years

    while candidate.year <= end_year:
        if not expr.month.matches(candidate.month):
            next_year, next_month = advance_month(candidate.year, candidate.month)
            candidate = candidate.replace(year=next_year, month=next_month, hour=0, minute=0)
            continue

        max_day = days_in_month(candidate.year, candidate.month)
        if candidate.day > max_day:
            next_year, next_month = advance_month(candidate.year, candidate.month)
            candidate = candidate.replace(year=next_year, month=next_month, day=1, hour=0, minute=0)
            continue

        if not _day_matches(expr, candidate):
            candidate = candidate.replace(hour=0, minute=0) + timedelta(days=1)
            continue

        if not expr.hour.matches(candidate.hour):
            candidate = candidate.replace(minute=0) + timedelta(hours=1)
            continue

        if not expr.minute.matches(candidate.minute):
            candidate = candidate + timedelta(minutes=1)
            continue

        return candidate

    raise ValueError(f"No matching run time found for {expr.raw!r} within {max_years} years of {after.isoformat()}")
