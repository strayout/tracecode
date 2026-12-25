"""Caching policy rules for storability, freshness, revalidation, and 304 merging."""

from __future__ import annotations

from typing import Dict, Mapping, Optional

from httpcache.headers import get_header, normalize_headers, parse_cache_control, parse_http_date
from httpcache.models import CacheEntry, HttpRequest, HttpResponse

CACHEABLE_METHODS = frozenset({"GET", "HEAD"})
CACHEABLE_STATUSES = frozenset({200, 203, 204, 206, 300, 301, 404, 405, 410, 414, 501})


def merge_304_headers(
    stored_headers: Mapping[str, str],
    response_headers: Mapping[str, str],
) -> Dict[str, str]:
    """Combine stored headers with updated headers from a 304 Not Modified response."""
    merged = normalize_headers(response_headers)
    merged.update(normalize_headers(stored_headers))
    return merged


class CachePolicy:
    """Evaluates HTTP cacheability and freshness decisions."""

    def __init__(self, default_ttl: float = 0.0) -> None:
        self.default_ttl = default_ttl

    def is_storable(self, request: HttpRequest, response: HttpResponse) -> bool:
        """Return True if the request/response pair may be stored in the cache."""
        if request.method.upper() not in CACHEABLE_METHODS:
            return False
        if response.status not in CACHEABLE_STATUSES:
            return False

        req_cc = parse_cache_control(get_header(request.headers, "cache-control"))
        resp_cc = parse_cache_control(get_header(response.headers, "cache-control"))

        if req_cc.no_cache or resp_cc.no_cache:
            return False
        return True

    def freshness_lifetime(self, entry: CacheEntry) -> Optional[float]:
        """Compute freshness lifetime in seconds for an entry, or None if unknown."""
        resp_cc = parse_cache_control(get_header(entry.response.headers, "cache-control"))
        if resp_cc.max_age is not None:
            return float(resp_cc.max_age)

        expires = parse_http_date(get_header(entry.response.headers, "expires"))
        date_hdr = parse_http_date(get_header(entry.response.headers, "date"))
        if expires is not None:
            base = date_hdr if date_hdr is not None else entry.stored_at
            return max(0.0, expires - base)

        if self.default_ttl > 0:
            return self.default_ttl
        return 0.0

    def is_fresh(self, entry: CacheEntry, now: float) -> bool:
        """Return True if the stored entry has not exceeded its freshness lifetime."""
        lifetime = self.freshness_lifetime(entry)
        if lifetime is None or lifetime <= 0:
            return False
        age = max(0.0, now - entry.stored_at)
        return age < lifetime

    def needs_revalidation(self, entry: CacheEntry, request: HttpRequest, now: float) -> bool:
        """Return True if the cache must revalidate this entry with the origin server."""
        return not self.is_fresh(entry, now)

    def build_conditional_headers(self, entry: CacheEntry) -> Dict[str, str]:
        """Build If-None-Match / If-Modified-Since headers from a cached entry."""
        headers: Dict[str, str] = {}
        etag = get_header(entry.response.headers, "etag")
        if etag is not None:
            headers["If-None-Match"] = etag
        last_modified = get_header(entry.response.headers, "last-modified")
        if last_modified is not None:
            headers["If-Modified-Since"] = last_modified
        return headers
