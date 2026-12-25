"""HTML escaping helpers and built-in template filters."""

from __future__ import annotations

import html
from typing import Any, Callable, Dict, Iterable


class Markup(str):
    """A string wrapper denoting content already safe for HTML output."""

    def __html__(self) -> str:
        return str(self)


def escape(value: Any) -> Markup:
    """HTML-escape value characters (&, <, >, \", ')."""
    text = str(value)
    return html.escape(text, quote=True)  # type: ignore[return-value]


def _filter_upper(value: Any) -> Any:
    return str(value).upper()


def _filter_lower(value: Any) -> Any:
    return str(value).lower()


def _filter_strip(value: Any) -> Any:
    return str(value).strip()


def _filter_title(value: Any) -> Any:
    return str(value).title()


def _filter_length(value: Any) -> int:
    return len(value)


def _filter_join(value: Iterable[Any], sep: str = ", ") -> str:
    return sep.join(str(item) for item in value)


def _filter_replace(value: Any, old: str, new: str) -> str:
    return str(value).replace(str(old), str(new))


def _filter_escape(value: Any) -> Markup:
    return escape(value)


def _filter_safe(value: Any) -> str:
    return str(value)


def _filter_default(value: Any, fallback: Any = "") -> Any:
    if value is None:
        return fallback
    return value


DEFAULT_FILTERS: Dict[str, Callable[..., Any]] = {
    "upper": _filter_upper,
    "lower": _filter_lower,
    "strip": _filter_strip,
    "title": _filter_title,
    "length": _filter_length,
    "join": _filter_join,
    "replace": _filter_replace,
    "escape": _filter_escape,
    "safe": _filter_safe,
    "default": _filter_default,
}
