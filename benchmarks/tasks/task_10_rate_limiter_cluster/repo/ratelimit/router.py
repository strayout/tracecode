"""Cluster router coordinating single-key and multi-key rate limit acquisitions."""

from __future__ import annotations

from typing import Mapping, Sequence, Union

from ratelimit.buckets import SlidingWindowLimiter, TokenBucket
from ratelimit.clock import Clock
from ratelimit.models import AcquireResult, Rule

Limiter = Union[TokenBucket, SlidingWindowLimiter]


class RateLimiterCluster:
    """Registry and coordinator for multiple named rate limiters."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._rules: dict[str, Rule] = {}
        self._limiters: dict[str, Limiter] = {}

    @property
    def clock(self) -> Clock:
        return self._clock

    def add_rule(self, rule: Rule) -> None:
        """Register or replace a rate limiting rule."""
        if rule.algorithm == "token_bucket":
            limiter: Limiter = TokenBucket(
                capacity=rule.capacity,
                refill_rate=rule.refill_rate,
                clock=self._clock,
            )
        elif rule.algorithm == "sliding_window":
            limiter = SlidingWindowLimiter(
                capacity=rule.capacity,
                window_seconds=rule.window_seconds,
                clock=self._clock,
            )
        else:
            raise ValueError(f"Unsupported algorithm: {rule.algorithm!r}")
        self._rules[rule.key] = rule
        self._limiters[rule.key] = limiter

    def limiter(self, key: str) -> Limiter:
        """Return the limiter instance registered for `key`."""
        if key not in self._limiters:
            raise KeyError(f"Unknown rate limit key: {key!r}")
        return self._limiters[key]

    def rule(self, key: str) -> Rule:
        """Return the Rule registered for `key`."""
        if key not in self._rules:
            raise KeyError(f"Unknown rate limit key: {key!r}")
        return self._rules[key]

    def keys(self) -> list[str]:
        """Return all registered limiter keys in insertion order."""
        return list(self._limiters.keys())

    def acquire(self, key: str, cost: int = 1) -> AcquireResult:
        """Acquire `cost` units from a single named limiter."""
        res = self.limiter(key).acquire(cost)
        if not res.allowed:
            return AcquireResult(
                allowed=False,
                remaining=res.remaining,
                retry_after=res.retry_after,
                rejected_key=key,
            )
        return res

    def acquire_all(self, keys: Sequence[str], cost: int = 1) -> AcquireResult:
        """Acquire `cost` units across every key in `keys` atomically."""
        if not keys:
            return AcquireResult(allowed=True, remaining=0.0, retry_after=0.0)
        return self._acquire_sequence([(k, cost) for k in keys])

    def acquire_many(self, costs: Mapping[str, int]) -> AcquireResult:
        """Acquire per-key costs across all keys in `costs` atomically."""
        if not costs:
            return AcquireResult(allowed=True, remaining=0.0, retry_after=0.0)
        return self._acquire_sequence(list(costs.items()))

    def _acquire_sequence(self, items: Sequence[tuple[str, int]]) -> AcquireResult:
        min_remaining = float("inf")
        for key, cost in items:
            res = self.limiter(key).acquire(cost)
            if not res.allowed:
                return AcquireResult(
                    allowed=False,
                    remaining=res.remaining,
                    retry_after=res.retry_after,
                    rejected_key=key,
                )
            if res.remaining < min_remaining:
                min_remaining = res.remaining
        return AcquireResult(allowed=True, remaining=min_remaining, retry_after=0.0)
