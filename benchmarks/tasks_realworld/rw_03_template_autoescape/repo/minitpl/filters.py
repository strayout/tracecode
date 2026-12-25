"""Built-in template filters."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .markup import Markup, escape

FilterFunc = Callable[..., Any]


def f_default(value: Any, fallback: Any = "") -> Any:
    return fallback if (value is None or value == "") else value


def f_escape(value: Any) -> str:
    return str(escape(value))


def f_safe(value: Any) -> Any:
    return Markup(str(value))


BUILTIN_FILTERS: dict[str, FilterFunc] = {
    "upper": lambda v: str(v).upper(),
    "lower": lambda v: str(v).lower(),
    "title": lambda v: str(v).title(),
    "trim": lambda v: str(v).strip(),
    "length": len,
    "default": f_default,
    "replace": lambda v, old, new: str(v).replace(str(old), str(new)),
    "join": lambda v, sep=", ": str(sep).join(str(item) for item in v),
    "escape": f_escape,
    "safe": f_safe,
}
