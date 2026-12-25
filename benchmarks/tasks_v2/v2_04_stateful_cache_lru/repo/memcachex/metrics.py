"""Hit/miss/expiry/eviction telemetry for TTLLRUCache."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class CacheMetrics:
    """Mutable counters tracking cache activity."""

    hits: int = 0
    misses: int = 0
    expired: int = 0
    evictions: int = 0
    puts: int = 0

    def record_hit(self) -> None:
        self.hits += 1

    def record_miss(self) -> None:
        self.misses += 1

    def record_expired(self) -> None:
        self.hits += 1
        self.misses += 1
        self.expired += 1

    def record_eviction(self) -> None:
        self.evictions += 1

    def record_put(self) -> None:
        self.puts += 1

    def reset(self) -> None:
        self.hits = 0
        self.misses = 0
        self.expired = 0
        self.evictions = 0
        self.puts = 0

    def snapshot(self, *, size: int, capacity: int, pinned: int) -> dict[str, int | float]:
        total_gets = self.hits + self.misses
        hit_rate = round(self.hits / total_gets, 4) if total_gets > 0 else 0.0
        return {
            "hits": self.hits,
            "misses": self.misses,
            "expired": self.expired,
            "evictions": self.evictions,
            "puts": self.puts,
            "size": size,
            "capacity": capacity,
            "pinned": pinned,
            "hit_rate": hit_rate,
        }
