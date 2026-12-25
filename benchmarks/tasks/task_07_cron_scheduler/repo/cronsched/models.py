"""Data models and exceptions for cron scheduling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet


class CronParseError(ValueError):
    """Raised when a cron expression cannot be parsed."""


@dataclass(frozen=True)
class CronField:
    """Parsed values and restriction flag for one cron field."""

    values: FrozenSet[int]
    restricted: bool = False

    def matches(self, value: int) -> bool:
        return value in self.values


@dataclass(frozen=True)
class CronExpression:
    """Five-field cron expression (minute, hour, day-of-month, month, day-of-week)."""

    minute: CronField
    hour: CronField
    day_of_month: CronField
    month: CronField
    day_of_week: CronField
    raw: str = ""


@dataclass(frozen=True)
class ScheduledJob:
    """Named job bound to a parsed cron expression."""

    name: str
    expression: CronExpression
    callback_name: str = ""
