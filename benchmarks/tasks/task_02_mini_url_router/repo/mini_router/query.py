from __future__ import annotations

from urllib.parse import unquote, unquote_plus


def parse_query_string(query: str) -> dict[str, list[str]]:
    """Parse a raw query string (without leading '?') into key -> list of decoded values."""
    if not query:
        return {}
    result: dict[str, list[str]] = {}
    for pair in query.split("&"):
        if not pair:
            continue
        if "=" in pair:
            raw_k, raw_v = pair.split("=", 1)
        else:
            raw_k, raw_v = pair, ""
        key = unquote(raw_k)
        val = unquote(raw_v)
        result.setdefault(key, []).append(val)
    return result


def decode_path_segment(segment: str) -> str:
    """Decode a URL path segment (preserving literal '+' characters)."""
    return unquote_plus(segment)
