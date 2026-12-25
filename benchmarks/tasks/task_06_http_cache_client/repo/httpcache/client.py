"""Caching HTTP client coordinating store, policy, and transport."""

from __future__ import annotations

import time
from typing import Callable, Optional

from httpcache.models import HttpRequest, HttpResponse
from httpcache.policy import CachePolicy, merge_304_headers
from httpcache.store import CacheStore

Transport = Callable[[HttpRequest], HttpResponse]


class CachedHttpClient:
    """Wraps a transport callable with RFC-style HTTP caching and revalidation."""

    def __init__(
        self,
        transport: Transport,
        store: Optional[CacheStore] = None,
        policy: Optional[CachePolicy] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.transport = transport
        self.store = store if store is not None else CacheStore()
        self.policy = policy if policy is not None else CachePolicy()
        self.clock = clock

    def send(self, request: HttpRequest) -> HttpResponse:
        now = self.clock()
        entry = self.store.get(request)

        if entry is not None:
            if not self.policy.needs_revalidation(entry, request, now):
                return entry.response

            cond_headers = self.policy.build_conditional_headers(entry)
            cond_request = request.with_headers(cond_headers) if cond_headers else request
            resp = self.transport(cond_request)
            now = self.clock()

            if resp.status == 304:
                merged_headers = merge_304_headers(entry.response.headers, resp.headers)
                updated_resp = HttpResponse(
                    status=entry.response.status,
                    headers=merged_headers,
                    body=entry.response.body,
                )
                if self.policy.is_storable(request, updated_resp):
                    self.store.put(request, updated_resp, now)
                else:
                    self.store.delete(request)
                return updated_resp

            if self.policy.is_storable(request, resp):
                self.store.put(request, resp, now)
            return resp

        resp = self.transport(request)
        now = self.clock()
        if self.policy.is_storable(request, resp):
            self.store.put(request, resp, now)
        return resp
