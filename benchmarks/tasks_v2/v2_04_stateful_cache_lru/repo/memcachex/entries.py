"""Cache entry representation and expiry checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class CacheEntry:
    """Single item stored inside TTLLRUCache."""

    key: str
    value: Any
    created_at: float
    ttl: float | None
    expires_at: float | None
    pinned: bool = False
    access_count: int = 0

    def is_expired(self, now: float) -> bool:
        """Return True when the entry has reached or passed its expiration time."""
        return self.expires_at is not None and now >= self.expires_at

    def remaining_ttl(self, now: float) -> float | None:
        """Return remaining lifetime in seconds, or None if the entry has no TTL."""
        if self.expires_at is None:
            return None
        return max(0.0, self.expires_at - now)
