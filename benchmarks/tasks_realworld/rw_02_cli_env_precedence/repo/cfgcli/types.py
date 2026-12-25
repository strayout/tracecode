"""Type coercion helpers for CLI, environment, and config values."""

from __future__ import annotations

from typing import Any

from .errors import OptionParseError

_TRUE_TOKENS = frozenset({"1", "true", "yes", "on"})
_FALSE_TOKENS = frozenset({"0", "false", "no", "off"})


def parse_bool(value: Any, name: str = "") -> bool:
    """Convert a scalar value to bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value in (0, 1):
            return bool(value)
        raise OptionParseError(f"Invalid boolean integer for {name!r}: {value!r}")
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _TRUE_TOKENS:
            return True
        if token in _FALSE_TOKENS:
            return False
        raise OptionParseError(f"Invalid boolean string for {name!r}: {value!r}")
    raise OptionParseError(f"Cannot convert {value!r} to bool for {name!r}")


def split_list(value: Any) -> list[str]:
    """Split a comma-delimited string or sequence into a list of strings."""
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, tuple):
        return [str(item) for item in value]
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        return [part.strip() for part in stripped.split(",")]
    return [str(value)]


def convert_value(value: Any, type_name: str, name: str = "") -> Any:
    """Coerce a raw option value according to its declared type name."""
    if type_name == "str":
        return str(value)
    if type_name == "int":
        if isinstance(value, bool):
            raise OptionParseError(f"Boolean is not a valid int for {name!r}")
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise OptionParseError(f"Invalid int for {name!r}: {value!r}") from exc
    if type_name == "float":
        if isinstance(value, bool):
            raise OptionParseError(f"Boolean is not a valid float for {name!r}")
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise OptionParseError(f"Invalid float for {name!r}: {value!r}") from exc
    if type_name == "bool":
        return parse_bool(value, name=name)
    raise OptionParseError(f"Unsupported option type {type_name!r} for {name!r}")
