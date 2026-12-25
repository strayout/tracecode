"""HTTP header normalization and directive parsing utilities."""

from __future__ import annotations

from email.utils import parsedate_to_datetime
from typing import Dict, Mapping, Optional

from httpcache.models import CacheDirectives


def normalize_headers(headers: Mapping[str, str]) -> Dict[str, str]:
    """Return a new dict with all header names lowercased."""
    return {k.lower(): v for k, v in headers.items()}


def get_header(headers: Mapping[str, str], name: str, default: Optional[str] = None) -> Optional[str]:
    """Case-insensitive header lookup."""
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return default


def parse_cache_control(header_value: Optional[str]) -> CacheDirectives:
    """Parse a Cache-Control header string into a CacheDirectives object."""
    if not header_value:
        return CacheDirectives()

    no_cache = False
    no_store = False
    must_revalidate = False
    private = False
    public = False
    immutable = False
    max_age: Optional[int] = None

    for raw_part in header_value.split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "=" in part:
            key, val = part.split("=", 1)
            key = key.strip().lower()
            val = val.strip().strip('"')
        else:
            key = part.lower()
            val = ""

        if key == "no-cache":
            no_cache = True
        elif key == "no-store":
            no_store = True
        elif key == "must-revalidate":
            must_revalidate = True
        elif key == "private":
            private = True
        elif key == "public":
            public = True
        elif key == "immutable":
            immutable = True
        elif key == "max-age":
            try:
                parsed = int(val)
                if parsed >= 0:
                    max_age = parsed
            except ValueError:
                pass

    return CacheDirectives(
        no_cache=no_cache,
        no_store=no_store,
        must_revalidate=must_revalidate,
        private=private,
        public=public,
        immutable=immutable,
        max_age=max_age,
    )


def parse_vary(header_value: Optional[str]) -> tuple[str, ...]:
    """Parse a Vary header into a sorted tuple of unique lowercase header names."""
    if not header_value:
        return ()
    tokens = {tok.strip().lower() for tok in header_value.split(",") if tok.strip()}
    return tuple(sorted(tokens))


def parse_http_date(header_value: Optional[str]) -> Optional[float]:
    """Parse an HTTP-date string into a Unix timestamp, or None on failure."""
    if not header_value:
        return None
    try:
        dt = parsedate_to_datetime(header_value)
        return dt.timestamp()
    except (TypeError, ValueError, IndexError):
        return None
