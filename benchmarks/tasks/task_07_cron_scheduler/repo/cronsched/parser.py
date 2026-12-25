"""Parser for standard five-field cron expressions and aliases."""

from __future__ import annotations

from typing import Dict, Set, Tuple

from cronsched.models import CronExpression, CronField, CronParseError

_MONTH_NAMES: Dict[str, int] = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4,
    "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8,
    "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}

_DOW_NAMES: Dict[str, int] = {
    "SUN": 0, "MON": 1, "TUE": 2, "WED": 3,
    "THU": 4, "FRI": 5, "SAT": 6,
}

_ALIASES: Dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_FIELD_SPECS: Tuple[Tuple[str, int, int], ...] = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day_of_month", 1, 31),
    ("month", 1, 12),
    ("day_of_week", 0, 7),
)


def _parse_value(token: str, field_name: str, min_val: int, max_val: int) -> int:
    upper = token.upper()
    if field_name == "month" and upper in _MONTH_NAMES:
        return _MONTH_NAMES[upper]
    if field_name == "day_of_week" and upper in _DOW_NAMES:
        return _DOW_NAMES[upper]
    try:
        value = int(token)
    except ValueError as exc:
        raise CronParseError(f"Invalid value {token!r} in {field_name}") from exc
    if value < min_val or value > max_val:
        raise CronParseError(f"Value {value} out of bounds [{min_val}, {max_val}] for {field_name}")
    return value


def _normalize_value(value: int, field_name: str) -> int:
    if field_name == "day_of_week" and value == 7:
        return 0
    return value


def _parse_segment(segment: str, field_name: str, min_val: int, max_val: int) -> Set[int]:
    if "/" in segment:
        base, step_raw = segment.split("/", 1)
        try:
            step = int(step_raw)
        except ValueError as exc:
            raise CronParseError(f"Invalid step {step_raw!r} in {field_name}") from exc
        if step <= 0:
            raise CronParseError(f"Step must be positive in {field_name}, got {step}")

        if base == "*":
            start = min_val
            end = max_val
        elif "-" in base:
            start_raw, _end_raw = base.split("-", 1)
            start = _parse_value(start_raw, field_name, min_val, max_val)
            end = max_val
        else:
            start = _parse_value(base, field_name, min_val, max_val)
            end = max_val

        return {_normalize_value(v, field_name) for v in range(min_val, end + 1, step)}

    if segment == "*":
        return {_normalize_value(v, field_name) for v in range(min_val, max_val + 1)}

    if "-" in segment:
        start_raw, end_raw = segment.split("-", 1)
        start = _parse_value(start_raw, field_name, min_val, max_val)
        end = _parse_value(end_raw, field_name, min_val, max_val)
        if start > end:
            raise CronParseError(f"Invalid range {segment!r} in {field_name}: start > end")
        return {_normalize_value(v, field_name) for v in range(start, end + 1)}

    value = _parse_value(segment, field_name, min_val, max_val)
    return {_normalize_value(value, field_name)}


def _parse_field(raw: str, field_name: str, min_val: int, max_val: int) -> CronField:
    token = raw.strip()
    if not token:
        raise CronParseError(f"Empty field for {field_name}")
    values: Set[int] = set()
    for part in token.split(","):
        part = part.strip()
        if not part:
            raise CronParseError(f"Empty list element in {field_name}: {raw!r}")
        values.update(_parse_segment(part, field_name, min_val, max_val))
    restricted = token != "*"
    return CronField(values=frozenset(values), restricted=restricted)


def parse_cron(expression: str) -> CronExpression:
    """Parse a five-field cron expression or standard @alias."""
    raw = expression.strip()
    if not raw:
        raise CronParseError("Cron expression must not be empty")

    expanded = _ALIASES.get(raw.lower(), raw)
    parts = expanded.split()
    if len(parts) != 5:
        raise CronParseError(f"Expected 5 cron fields, got {len(parts)} in {expression!r}")

    fields = [
        _parse_field(part, name, lo, hi)
        for part, (name, lo, hi) in zip(parts, _FIELD_SPECS)
    ]
    return CronExpression(
        minute=fields[0],
        hour=fields[1],
        day_of_month=fields[2],
        month=fields[3],
        day_of_week=fields[4],
        raw=raw,
    )
