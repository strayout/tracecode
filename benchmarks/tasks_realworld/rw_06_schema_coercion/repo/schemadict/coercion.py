"""Primitive coercion helpers used when strict=False."""

from __future__ import annotations

import math
from typing import Any

_TRUE_STRS = frozenset({"true", "1", "yes", "on"})
_FALSE_STRS = frozenset({"false", "0", "no", "off"})


def coerce_int(value: Any) -> int:
    """Convert a compatible value to int."""
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        raise ValueError(f"Cannot losslessly coerce float {value!r} to int")
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError as exc:
            raise ValueError(f"Cannot coerce string {value!r} to int") from exc
    raise ValueError(f"Cannot coerce {type(value).__name__} to int")


def coerce_float(value: Any) -> float:
    """Convert a compatible value to float."""
    if isinstance(value, (int, float)):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(f"Non-finite float {value!r} is not allowed")
        return result
    if isinstance(value, str):
        text = value.strip()
        try:
            result = float(text)
        except ValueError as exc:
            raise ValueError(f"Cannot coerce string {value!r} to float") from exc
        if not math.isfinite(result):
            raise ValueError(f"Non-finite float {value!r} is not allowed")
        return result
    raise ValueError(f"Cannot coerce {type(value).__name__} to float")


def coerce_bool(value: Any) -> bool:
    """Convert a compatible value to bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _TRUE_STRS:
            return True
        if token in _FALSE_STRS:
            return False
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError(f"Cannot coerce {value!r} to bool")
