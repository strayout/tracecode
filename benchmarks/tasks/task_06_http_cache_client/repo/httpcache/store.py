"""In-memory HTTP cache storage with Vary support."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from httpcache.headers import get_header, normalize_headers
from httpcache.models import CacheEntry, HttpRequest, HttpResponse


def _raw_vary_names(response: HttpResponse) -> Tuple[str, ...]:
    raw = get_header(response.headers, "vary")
    if not raw:
        return ()
    return tuple(tok.strip() for tok in raw.split(",") if tok.strip())


def _build_vary_key(vary_names: Tuple[str, ...], request_headers: Dict[str, str]) -> Tuple[Tuple[str, str], ...]:
    return tuple((name, request_headers.get(name, "")) for name in vary_names)


class CacheStore:
    """Stores cached HTTP responses indexed by method, URL, and Vary selectors."""

    def __init__(self) -> None:
        self._entries: Dict[Tuple[str, str], List[Tuple[Tuple[Tuple[str, str], ...], CacheEntry]]] = {}

    def get(self, request: HttpRequest) -> Optional[CacheEntry]:
        """Look up a matching CacheEntry for the request, or return None."""
        bucket_key = (request.method.upper(), request.url)
        variants = self._entries.get(bucket_key)
        if not variants:
            return None

        req_headers = dict(request.headers)
        for stored_key, entry in variants:
            candidate_key = _build_vary_key(entry.vary_headers, req_headers)
            if candidate_key == stored_key:
                return entry
        return None

    def put(self, request: HttpRequest, response: HttpResponse, stored_at: float) -> CacheEntry:
        """Store a response for the given request, replacing matching variants."""
        vary_names = _raw_vary_names(response)
        req_headers = normalize_headers(request.headers)
        entry = CacheEntry(
            method=request.method.upper(),
            url=request.url,
            response=response,
            stored_at=stored_at,
            vary_headers=vary_names,
            request_headers=req_headers,
        )
        vary_key = _build_vary_key(vary_names, dict(request.headers))
        bucket_key = (request.method.upper(), request.url)
        variants = self._entries.setdefault(bucket_key, [])
        for idx, (existing_key, existing_entry) in enumerate(variants):
            if existing_key == vary_key and existing_entry.vary_headers == vary_names:
                variants[idx] = (vary_key, entry)
                return entry
        variants.append((vary_key, entry))
        return entry

    def delete(self, request: HttpRequest) -> bool:
        """Remove the matching cached variant for the request if present."""
        bucket_key = (request.method.upper(), request.url)
        variants = self._entries.get(bucket_key)
        if not variants:
            return False
        req_headers = dict(request.headers)
        for idx, (stored_key, entry) in enumerate(variants):
            if _build_vary_key(entry.vary_headers, req_headers) == stored_key:
                del variants[idx]
                if not variants:
                    del self._entries[bucket_key]
                return True
        return False

    def clear(self) -> None:
        self._entries.clear()

    def count(self) -> int:
        return sum(len(variants) for variants in self._entries.values())
