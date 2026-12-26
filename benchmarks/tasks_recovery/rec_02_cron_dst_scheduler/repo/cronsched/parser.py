"""5-field cron expression parser with standard macro aliases."""

from __future__ import annotations

from dataclasses import dataclass

from cronsched.fields import (
    DOM_SPEC,
    DOW_SPEC,
    HOUR_SPEC,
    MINUTE_SPEC,
    MONTH_SPEC,
    CronField,
    parse_field,
)


class CronParseError(ValueError):
    """Raised when a full 5-field cron expression cannot be parsed."""


_MACROS: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}


@dataclass(frozen=True)
class CronExpression:
    """Parsed 5-field cron schedule."""

    raw: str
    minute: CronField
    hour: CronField
    dom: CronField
    month: CronField
    dow: CronField

    def summary(self) -> str:
        return (
            f"min={self.minute.raw} hr={self.hour.raw} "
            f"dom={self.dom.raw} mon={self.month.raw} dow={self.dow.raw}"
        )


def parse_cron(expr: str) -> CronExpression:
    """Parse a 5-field cron string or standard @macro into a CronExpression."""
    cleaned = expr.strip()
    if not cleaned:
        raise CronParseError("Cron expression cannot be empty")
    expanded = _MACROS.get(cleaned.lower(), cleaned)
    parts = expanded.split()
    if len(parts) != 5:
        raise CronParseError(f"Expected 5 cron fields, got {len(parts)}: {expr!r}")

    return CronExpression(
        raw=cleaned,
        minute=parse_field(parts[0], MINUTE_SPEC),
        hour=parse_field(parts[1], HOUR_SPEC),
        dom=parse_field(parts[2], DOM_SPEC),
        month=parse_field(parts[3], MONTH_SPEC),
        dow=parse_field(parts[4], DOW_SPEC),
    )
