"""OrderedDict-backed TTL + LRU cache supporting pinned keys and resizing."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

from memcachex.clock import Clock, SystemClock
from memcachex.entries import CacheEntry
from memcachex.metrics import CacheMetrics


class TTLLRUCache:
    """In-memory cache combining per-entry TTL, LRU eviction, and key pinning."""

    def __init__(
        self,
        capacity: int,
        *,
        default_ttl: float | None = None,
        refresh_guard_seconds: float = 5.0,
        clock: Clock | None = None,
    ) -> None:
        if capacity < 0:
            raise ValueError("capacity must be non-negative")
        if default_ttl is not None and default_ttl < 0:
            raise ValueError("default_ttl must be non-negative")
        self._capacity = capacity
        self._default_ttl = default_ttl
        self._refresh_guard_seconds = max(0.0, float(refresh_guard_seconds))
        self._clock: Clock = clock if clock is not None else SystemClock()
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()
        self._metrics = CacheMetrics()

    @property
    def capacity(self) -> int:
        return self._capacity

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        entry = self._entries.get(key)
        if entry is None:
            return False
        return not entry.is_expired(self._clock.now())

    def _evict_lru_unpinned(self, target_capacity: int) -> int:
        """Evict unpinned entries in LRU-to-MRU order until len <= target_capacity."""
        evicted = 0
        for key in list(self._entries.keys()):
            if len(self._entries) <= target_capacity:
                break
            entry = self._entries[key]
            if entry.pinned:
                continue
            del self._entries[key]
            self._metrics.record_eviction()
            evicted += 1
        return evicted

    def purge_expired(self) -> int:
        """Remove all entries that have reached or passed expiry at current clock time."""
        now = self._clock.now()
        removed = 0
        for key in list(self._entries.keys()):
            if self._entries[key].is_expired(now):
                del self._entries[key]
                self._metrics.expired += 1
                removed += 1
        return removed

    def put(
        self,
        key: str,
        value: Any,
        *,
        ttl: float | None = None,
        pinned: bool | None = None,
    ) -> None:
        """Insert or update a cache entry."""
        now = self._clock.now()
        effective_ttl = self._default_ttl if ttl is None else ttl
        if effective_ttl is not None and effective_ttl < 0:
            raise ValueError("ttl must be non-negative")
        expires_at = None if effective_ttl is None else now + float(effective_ttl)

        existing = self._entries.get(key)
        is_pinned = existing.pinned if (pinned is None and existing is not None) else bool(pinned)

        entry = CacheEntry(
            key=key,
            value=value,
            created_at=now,
            ttl=effective_ttl,
            expires_at=expires_at,
            pinned=is_pinned,
        )
        self._metrics.record_put()

        if self._capacity == 0 and not is_pinned:
            return

        if key in self._entries:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            return

        self.purge_expired()
        if len(self._entries) >= self._capacity:
            self._evict_lru_unpinned(max(0, self._capacity - 1))

        if len(self._entries) >= self._capacity and not is_pinned:
            # All remaining slots are occupied by live pinned entries.
            return
        self._entries[key] = entry
        self._entries.move_to_end(key)

    def get(self, key: str, default: Any = None) -> Any:
        """Fetch an entry, refreshing LRU recency on live hits and removing expired entries."""
        entry = self._entries.get(key)
        if entry is None:
            self._metrics.record_miss()
            return default

        now = self._clock.now()
        if entry.is_expired(now):
            del self._entries[key]
            self._metrics.record_expired()
            return default

        entry.access_count += 1
        self._metrics.record_hit()

        remaining = entry.remaining_ttl(now)
        if remaining is not None and remaining <= self._refresh_guard_seconds:
            return entry.value

        self._entries.move_to_end(key)
        return entry.value

    def delete(self, key: str) -> bool:
        """Remove a key from the cache if present."""
        if key in self._entries:
            del self._entries[key]
            return True
        return False

    def pin(self, key: str) -> bool:
        """Pin an existing live entry so it is protected from capacity eviction."""
        entry = self._entries.get(key)
        if entry is None or entry.is_expired(self._clock.now()):
            return False
        entry.pinned = True
        return True

    def unpin(self, key: str) -> bool:
        """Unpin an existing entry so it becomes eligible for eviction again."""
        entry = self._entries.get(key)
        if entry is None:
            return False
        entry.pinned = False
        return True

    def resize(self, new_capacity: int) -> int:
        """Resize cache capacity and return the number of capacity-evicted entries."""
        if new_capacity < 0:
            raise ValueError("new_capacity must be non-negative")
        self._capacity = new_capacity
        self.purge_expired()
        evicted = 0
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)
            self._metrics.record_eviction()
            evicted += 1
        return evicted

    def keys_lru_to_mru(self) -> list[str]:
        """Return currently stored keys ordered from least-recently to most-recently used."""
        return list(self._entries.keys())

    def stats(self) -> dict[str, int | float]:
        """Return a snapshot of current cache counters and occupancy."""
        pinned = sum(1 for e in self._entries.values() if e.pinned)
        return self._metrics.snapshot(
            size=len(self._entries),
            capacity=self._capacity,
            pinned=pinned,
        )
