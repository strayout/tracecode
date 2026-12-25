"""Data models for HTTP requests, responses, and cache entries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional


@dataclass(frozen=True)
class HttpRequest:
    """Minimal HTTP request representation."""

    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)

    def with_headers(self, extra: Mapping[str, str]) -> "HttpRequest":
        merged = dict(self.headers)
        existing_lower = {k.lower(): k for k in merged}
        for key, value in extra.items():
            prev = existing_lower.get(key.lower())
            if prev is not None and prev != key:
                del merged[prev]
            merged[key] = value
            existing_lower[key.lower()] = key
        return HttpRequest(method=self.method, url=self.url, headers=merged)


@dataclass(frozen=True)
class HttpResponse:
    """Minimal HTTP response representation."""

    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""


@dataclass(frozen=True)
class CacheDirectives:
    """Parsed subset of RFC 9111 Cache-Control directives."""

    no_cache: bool = False
    no_store: bool = False
    must_revalidate: bool = False
    private: bool = False
    public: bool = False
    immutable: bool = False
    max_age: Optional[int] = None


@dataclass(frozen=True)
class CacheEntry:
    """Stored response plus metadata needed for freshness and Vary matching."""

    method: str
    url: str
    response: HttpResponse
    stored_at: float
    vary_headers: tuple[str, ...]
    request_headers: Dict[str, str]
