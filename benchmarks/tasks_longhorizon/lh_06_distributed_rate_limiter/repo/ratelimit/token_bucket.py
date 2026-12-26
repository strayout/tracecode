"""Token-bucket rate limiter with burst capacity and refill tracking."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ratelimit.clock import Clock, ManualClock
from ratelimit.models import BucketSnapshot, RateLimitDecision, TokenBucketConfig


@dataclass
class _BucketState:
    tokens: int
    last_refill_ms: int


class TokenBucketLimiter:
    """Per-key token bucket supporting weighted requests and refunds."""

    def __init__(self, config: TokenBucketConfig, *, clock: Clock | None = None) -> None:
        self.config = config
        self.clock: Clock = clock if clock is not None else ManualClock()
        self._buckets: dict[str, _BucketState] = {}

    def _get_or_init(self, key: str, now_ms: int) -> _BucketState:
        state = self._buckets.get(key)
        if state is None:
            state = _BucketState(tokens=self.config.capacity, last_refill_ms=now_ms)
            self._buckets[key] = state
        return state

    def _refill(self, state: _BucketState, now_ms: int) -> None:
        elapsed_ms = max(0, now_ms - state.last_refill_ms)
        if elapsed_ms == 0:
            return
        added = int((elapsed_ms / 1000.0) * self.config.refill_per_sec)
        state.tokens = min(self.config.capacity, state.tokens + added)
        state.last_refill_ms = now_ms

    def consume(self, key: str, cost: int = 1) -> RateLimitDecision:
        if cost <= 0:
            raise ValueError("cost must be positive")
        now_ms = self.clock.now_ms()
        state = self._get_or_init(key, now_ms)
        self._refill(state, now_ms)

        if state.tokens >= cost:
            state.tokens -= cost
            return RateLimitDecision(
                allowed=True,
                remaining=float(state.tokens),
                limit=self.config.capacity,
                retry_after_ms=0,
            )

        deficit = cost - state.tokens
        retry_ms = math.ceil((deficit / self.config.refill_per_sec) * 1000.0)
        return RateLimitDecision(
            allowed=False,
            remaining=float(state.tokens),
            limit=self.config.capacity,
            retry_after_ms=max(1, retry_ms),
        )

    def refund(self, key: str, cost: int = 1) -> None:
        if cost <= 0:
            return
        now_ms = self.clock.now_ms()
        state = self._get_or_init(key, now_ms)
        self._refill(state, now_ms)
        state.tokens = min(self.config.capacity, state.tokens + cost)

    def available(self, key: str) -> float:
        now_ms = self.clock.now_ms()
        state = self._get_or_init(key, now_ms)
        self._refill(state, now_ms)
        return float(state.tokens)

    def snapshot(self, key: str) -> BucketSnapshot:
        now_ms = self.clock.now_ms()
        state = self._get_or_init(key, now_ms)
        self._refill(state, now_ms)
        return BucketSnapshot(
            key=key,
            tokens=float(state.tokens),
            capacity=self.config.capacity,
            refill_per_sec=self.config.refill_per_sec,
            last_refill_ms=state.last_refill_ms,
        )

    def reset(self, key: str | None = None) -> None:
        if key is None:
            self._buckets.clear()
        else:
            self._buckets.pop(key, None)
