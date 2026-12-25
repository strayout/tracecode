"""HTML escaping and Markup wrapper."""

from __future__ import annotations

import html


class Markup(str):
    """String subclass marked as already safe for HTML output."""

    def __html__(self) -> "Markup":
        return self


def escape(value: object) -> Markup:
    """Escape a value for HTML output without double-escaping Markup."""
    if isinstance(value, Markup):
        return value
    return Markup(html.escape(str(value), quote=True))
