"""Token bucket and sliding window rate limiter implementations."""

from __future__ import annotations

from ratelimit.clock import Clock
from ratelimit.models import AcquireResult, BucketState, WindowState


class TokenBucket:
    """Continuous-refill token bucket limiter."""

    def __init__(
        self,
        capacity: int,
        refill_rate: float,
        clock: Clock,
        initial_tokens: float | None = None,
    ) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if refill_rate < 0:
            raise ValueError("refill_rate must be non-negative")
        self.capacity = int(capacity)
        self.refill_rate = float(refill_rate)
        self._clock = clock
        start_tokens = float(capacity) if initial_tokens is None else float(initial_tokens)
        self._tokens = min(float(self.capacity), max(0.0, start_tokens))
        self._last_refill = clock.now()

    def _refill(self, now: float) -> None:
        elapsed = now - self._last_refill
        if elapsed <= 0:
            return
        added = int(elapsed * self.refill_rate)
        self._tokens = self._tokens + added
        self._last_refill = now

    def available(self) -> float:
        """Return currently available tokens after applying refill."""
        self._refill(self._clock.now())
        return self._tokens

    def acquire(self, cost: int = 1) -> AcquireResult:
        """Attempt to consume `cost` tokens from the bucket."""
        if cost <= 0:
            raise ValueError("cost must be positive")
        now = self._clock.now()
        self._refill(now)

        if self._tokens >= cost:
            self._tokens -= cost
            return AcquireResult(allowed=True, remaining=self._tokens, retry_after=0.0)

        deficit = cost - self._tokens
        retry_after = float("inf") if self.refill_rate == 0 else deficit / self.refill_rate
        return AcquireResult(allowed=False, remaining=self._tokens, retry_after=retry_after)

    def state(self) -> BucketState:
        """Capture an immutable snapshot of this bucket's internal state."""
        return BucketState(tokens=self._tokens, last_refill=self._last_refill)

    def restore(self, snapshot: BucketState) -> None:
        """Restore internal state from a previously captured BucketState."""
        self._tokens = snapshot.tokens
        self._last_refill = snapshot.last_refill


class SlidingWindowLimiter:
    """Exact-timestamp sliding window rate limiter."""

    def __init__(self, capacity: int, window_seconds: float, clock: Clock) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.capacity = int(capacity)
        self.window_seconds = float(window_seconds)
        self._clock = clock
        self._timestamps: list[float] = []

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        self._timestamps = [ts for ts in self._timestamps if ts >= cutoff]

    def available(self) -> int:
        """Return the number of remaining slots in the current window."""
        self._prune(self._clock.now())
        return max(0, self.capacity - len(self._timestamps))

    def acquire(self, cost: int = 1) -> AcquireResult:
        """Attempt to reserve `cost` slots within the active sliding window."""
        if cost <= 0:
            raise ValueError("cost must be positive")
        now = self._clock.now()
        self._prune(now)

        if len(self._timestamps) + cost <= self.capacity:
            self._timestamps.extend([now] * cost)
            remaining = self.capacity - len(self._timestamps)
            return AcquireResult(allowed=True, remaining=float(remaining), retry_after=0.0)

        if cost > self.capacity:
            retry_after = float("inf")
        else:
            excess = len(self._timestamps) + cost - self.capacity
            oldest_to_expire = self._timestamps[excess - 1]
            retry_after = max(0.0, (oldest_to_expire + self.window_seconds) - now)
        remaining = max(0, self.capacity - len(self._timestamps))
        return AcquireResult(allowed=False, remaining=float(remaining), retry_after=retry_after)

    def state(self) -> WindowState:
        """Capture an immutable snapshot of this limiter's internal timestamps."""
        return WindowState(timestamps=tuple(self._timestamps))

    def restore(self, snapshot: WindowState) -> None:
        """Restore internal timestamps from a previously captured WindowState."""
        self._timestamps = list(snapshot.timestamps)
