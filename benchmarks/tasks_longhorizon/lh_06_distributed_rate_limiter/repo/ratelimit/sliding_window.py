"""Exact sliding-window rate limiter with weighted entries and refund support."""

from __future__ import annotations

from collections import deque

from ratelimit.clock import Clock, ManualClock
from ratelimit.models import RateLimitDecision, SlidingWindowConfig


class SlidingWindowLimiter:
    """Tracks per-key request timestamps within a moving millisecond window."""

    def __init__(self, config: SlidingWindowConfig, *, clock: Clock | None = None) -> None:
        self.config = config
        self.clock: Clock = clock if clock is not None else ManualClock()
        self._windows: dict[str, deque[tuple[int, int]]] = {}

    def _evict(self, entries: deque[tuple[int, int]], now_ms: int) -> None:
        cutoff = now_ms - self.config.window_ms
        while entries and entries[0][0] < cutoff:
            entries.popleft()

    def _current_usage(self, entries: deque[tuple[int, int]]) -> int:
        return len(entries)

    def consume(self, key: str, cost: int = 1) -> RateLimitDecision:
        if cost <= 0:
            raise ValueError("cost must be positive")
        now_ms = self.clock.now_ms()
        entries = self._windows.setdefault(key, deque())
        self._evict(entries, now_ms)

        used = self._current_usage(entries)
        if used + cost <= self.config.limit:
            entries.append((now_ms, 1))
            remaining = self.config.limit - (used + cost)
            return RateLimitDecision(
                allowed=True,
                remaining=float(remaining),
                limit=self.config.limit,
                retry_after_ms=0,
            )

        retry_after = self.config.window_ms
        if entries:
            oldest_ts = entries[0][0]
            retry_after = max(1, (oldest_ts + self.config.window_ms) - now_ms)
        return RateLimitDecision(
            allowed=False,
            remaining=float(max(0, self.config.limit - used)),
            limit=self.config.limit,
            retry_after_ms=retry_after,
        )

    def refund(self, key: str, cost: int = 1) -> None:
        if cost <= 0:
            return
        entries = self._windows.get(key)
        if not entries:
            return
        to_refund = cost
        while entries and to_refund > 0:
            ts, weight = entries.pop()
            if weight > to_refund:
                entries.append((ts, weight - to_refund))
                to_refund = 0
            else:
                to_refund -= weight

    def used(self, key: str) -> int:
        now_ms = self.clock.now_ms()
        entries = self._windows.setdefault(key, deque())
        self._evict(entries, now_ms)
        return self._current_usage(entries)

    def remaining(self, key: str) -> int:
        return max(0, self.config.limit - self.used(key))

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._windows.clear()
        else:
            self._windows.pop(key, None)
