"""LRU decision cache with invalidation helpers for PolicyEngine."""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any

from authz.models import AccessRequest, Decision


class DecisionCache:
    """Bounded LRU cache storing authorization decisions."""

    def __init__(self, max_entries: int = 1024) -> None:
        self._max_entries = max(1, max_entries)
        self._store: OrderedDict[str, tuple[Decision, set[str]]] = OrderedDict()
        self._version: int = 0
        self.hits: int = 0
        self.misses: int = 0

    @property
    def version(self) -> int:
        return self._version

    @staticmethod
    def make_key(req: AccessRequest) -> str:
        ctx_blob = json.dumps(req.context, sort_keys=True, default=str)
        return f"{req.principal_id}|{req.action}|{req.resource}|{ctx_blob}"

    def get(self, req: AccessRequest) -> Decision | None:
        key = self.make_key(req)
        entry = self._store.get(key)
        if entry is None:
            self.misses += 1
            return None
        self._store.move_to_end(key)
        self.hits += 1
        decision, _ = entry
        return Decision(
            allowed=decision.allowed,
            effect=decision.effect,
            matched_rule_ids=decision.matched_rule_ids,
            effective_roles=decision.effective_roles,
            reason=decision.reason,
            cached=True,
        )

    def put(self, req: AccessRequest, decision: Decision, direct_roles: set[str]) -> None:
        key = self.make_key(req)
        self._store[key] = (decision, set(direct_roles))
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    def invalidate_role(self, role_id: str) -> int:
        """Evict cached entries whose direct roles include `role_id`."""
        to_delete = [k for k, (_, roles) in self._store.items() if role_id in roles]
        for k in to_delete:
            del self._store[k]
        return len(to_delete)

    def invalidate_principal(self, principal_id: str) -> int:
        prefix = f"{principal_id}|"
        to_delete = [k for k in self._store if k.startswith(prefix)]
        for k in to_delete:
            del self._store[k]
        return len(to_delete)

    def invalidate_all(self) -> int:
        count = len(self._store)
        self._store.clear()
        self._version += 1
        return count

    def size(self) -> int:
        return len(self._store)

    def stats(self) -> dict[str, Any]:
        return {
            "entries": len(self._store),
            "version": self._version,
            "hits": self.hits,
            "misses": self.misses,
        }
