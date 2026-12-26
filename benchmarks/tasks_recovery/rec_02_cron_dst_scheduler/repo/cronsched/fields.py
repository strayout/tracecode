"""Cron field specifications and range/step/name parser."""

from __future__ import annotations

from dataclasses import dataclass


class CronFieldError(ValueError):
    """Raised when a cron field token is syntactically invalid or out of bounds."""


@dataclass(frozen=True)
class FieldSpec:
    name: str
    min_value: int
    max_value: int
    names: dict[str, int] | None = None
    allow_seven_as_zero: bool = False


MINUTE_SPEC = FieldSpec("minute", 0, 59)
HOUR_SPEC = FieldSpec("hour", 0, 23)
DOM_SPEC = FieldSpec("day_of_month", 1, 31)
MONTH_SPEC = FieldSpec(
    "month",
    1,
    12,
    names={
        "JAN": 1,
        "FEB": 2,
        "MAR": 3,
        "APR": 4,
        "MAY": 5,
        "JUN": 6,
        "JUL": 7,
        "AUG": 8,
        "SEP": 9,
        "OCT": 10,
        "NOV": 11,
        "DEC": 12,
    },
)
DOW_SPEC = FieldSpec(
    "day_of_week",
    0,
    6,
    names={
        "SUN": 0,
        "MON": 1,
        "TUE": 2,
        "WED": 3,
        "THU": 4,
        "FRI": 5,
        "SAT": 6,
    },
    allow_seven_as_zero=True,
)


@dataclass(frozen=True)
class CronField:
    spec: FieldSpec
    raw: str
    values: frozenset[int]
    is_wildcard: bool

    def matches(self, value: int) -> bool:
        return value in self.values

    def sorted_values(self) -> list[int]:
        return sorted(self.values)


def _parse_atom(token: str, spec: FieldSpec) -> int:
    upper = token.strip().upper()
    if not upper:
        raise CronFieldError(f"Empty token in {spec.name}")
    if spec.names and upper in spec.names:
        return spec.names[upper]
    try:
        val = int(upper)
    except ValueError as exc:
        raise CronFieldError(f"Invalid {spec.name} value: {token!r}") from exc
    if val < spec.min_value or val > spec.max_value:
        raise CronFieldError(
            f"{spec.name} value {val} outside [{spec.min_value}, {spec.max_value}]"
        )
    return val


def parse_field(raw: str, spec: FieldSpec) -> CronField:
    """Parse a single cron field string (lists, ranges, steps, wildcards, aliases)."""
    cleaned = raw.strip()
    if not cleaned:
        raise CronFieldError(f"Empty {spec.name} field")

    is_wildcard = cleaned == "*"
    values: set[int] = set()

    for part in cleaned.split(","):
        part = part.strip()
        if not part:
            raise CronFieldError(f"Empty list element in {spec.name}: {raw!r}")

        if "/" in part:
            pieces = part.split("/")
            if len(pieces) != 2:
                raise CronFieldError(f"Invalid step syntax in {spec.name}: {part!r}")
            base_str, step_str = pieces[0].strip(), pieces[1].strip()
            try:
                step = int(step_str)
            except ValueError as exc:
                raise CronFieldError(f"Non-integer step in {spec.name}: {step_str!r}") from exc
            if step <= 0:
                raise CronFieldError(f"Step must be positive in {spec.name}: {step}")

            if base_str == "*":
                start, end = spec.min_value, spec.max_value
                for v in range(start, end + 1, step):
                    values.add(v)
            elif "-" in base_str:
                bounds = base_str.split("-")
                if len(bounds) != 2:
                    raise CronFieldError(f"Invalid range in {spec.name}: {base_str!r}")
                start = _parse_atom(bounds[0], spec)
                end = _parse_atom(bounds[1], spec)
                if start > end:
                    raise CronFieldError(f"Range start > end in {spec.name}: {base_str!r}")
                for v in range(start, end, step):
                    values.add(v)
            else:
                raise CronFieldError(f"Unsupported step base in {spec.name}: {part!r}")
        elif part == "*":
            values.update(range(spec.min_value, spec.max_value + 1))
        elif "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2:
                raise CronFieldError(f"Invalid range in {spec.name}: {part!r}")
            start = _parse_atom(bounds[0], spec)
            end = _parse_atom(bounds[1], spec)
            if start > end:
                raise CronFieldError(f"Range start > end in {spec.name}: {part!r}")
            values.update(range(start, end + 1))
        else:
            values.add(_parse_atom(part, spec))

    if not values:
        raise CronFieldError(f"No values parsed for {spec.name}: {raw!r}")

    return CronField(spec=spec, raw=cleaned, values=frozenset(values), is_wildcard=is_wildcard)
