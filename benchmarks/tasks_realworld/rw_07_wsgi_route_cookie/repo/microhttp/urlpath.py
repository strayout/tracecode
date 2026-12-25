"""URL path normalization and segment splitting helpers."""

from __future__ import annotations

from urllib.parse import unquote


def normalize_path(path: str, strip_trailing_slash: bool = True) -> str:
    """Normalize a raw request path to start with a single leading slash."""
    if not path:
        return "/"
    if not path.startswith("/"):
        path = "/" + path
    if strip_trailing_slash and len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
        if not path:
            return "/"
    return path


def split_path(raw_path: str) -> list[str]:
    """Split a URL path into decoded non-empty segments."""
    decoded = unquote(raw_path)
    normalized = normalize_path(decoded, strip_trailing_slash=True)
    if normalized == "/":
        return []
    return [seg for seg in normalized.lstrip("/").split("/") if seg != ""]
