"""Cron date/time matching and forward next-run scheduling engine."""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from typing import Iterator

from cronsched.parser import CronExpression, parse_cron


class ScheduleExhaustedError(RuntimeError):
    """Raised when no matching run time exists within the search horizon."""


def cron_weekday(dt: datetime) -> int:
    """Convert Python weekday (Mon=0..Sun=6) to cron weekday (Sun=0, Mon=1..Sat=6)."""
    return (dt.weekday() + 1) % 7


class CronEvaluator:
    """Evaluates whether datetimes match a CronExpression and finds upcoming runs."""

    def __init__(self, expr: CronExpression | str, *, max_search_years: int = 1) -> None:
        self.expr: CronExpression = parse_cron(expr) if isinstance(expr, str) else expr
        self.max_search_years = max(1, max_search_years)

    def matches_day(self, dt: datetime) -> bool:
        """Check whether `dt`'s calendar day matches DOM and DOW constraints."""
        dom_ok = self.expr.dom.matches(dt.day)
        dow_ok = self.expr.dow.matches(cron_weekday(dt))
        return dom_ok and dow_ok

    def matches(self, dt: datetime) -> bool:
        """Return True if `dt` (at minute precision) matches all 5 cron fields."""
        return (
            self.expr.month.matches(dt.month)
            and self.matches_day(dt)
            and self.expr.hour.matches(dt.hour)
            and self.expr.minute.matches(dt.minute)
        )

    def next_run(self, after: datetime) -> datetime:
        """Return the earliest datetime strictly after `after` matching the schedule."""
        candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit_year = candidate.year + self.max_search_years

        while candidate.year <= limit_year:
            if not self.expr.month.matches(candidate.month):
                candidate = self._advance_month(candidate)
                continue

            if not self.matches_day(candidate):
                candidate = self._advance_day(candidate)
                continue

            if not self.expr.hour.matches(candidate.hour):
                candidate = self._advance_hour(candidate)
                continue

            if not self.expr.minute.matches(candidate.minute):
                candidate = candidate + timedelta(minutes=1)
                continue

            return candidate

        raise ScheduleExhaustedError(
            f"No run found for {self.expr.raw!r} within {self.max_search_years} years after {after.isoformat()}"
        )

    @staticmethod
    def _advance_month(dt: datetime) -> datetime:
        if dt.month == 12:
            return dt.replace(year=dt.year + 1, month=1, day=1, hour=0, minute=0)
        return dt.replace(month=dt.month + 1, day=1, hour=0, minute=0)

    @staticmethod
    def _advance_day(dt: datetime) -> datetime:
        days_in_month = calendar.monthrange(dt.year, dt.month)[1]
        if dt.day < days_in_month:
            return dt.replace(day=dt.day + 1, hour=0, minute=0)
        return CronEvaluator._advance_month(dt)

    @staticmethod
    def _advance_hour(dt: datetime) -> datetime:
        if dt.hour < 23:
            return dt.replace(hour=dt.hour + 1, minute=0)
        return CronEvaluator._advance_day(dt)

    def iter_runs(self, after: datetime, count: int) -> Iterator[datetime]:
        cur = after
        for _ in range(count):
            cur = self.next_run(cur)
            yield cur


def next_run(expr: str, after: datetime) -> datetime:
    return CronEvaluator(expr).next_run(after)


def iter_runs(expr: str, after: datetime, count: int) -> list[datetime]:
    return list(CronEvaluator(expr).iter_runs(after, count))
