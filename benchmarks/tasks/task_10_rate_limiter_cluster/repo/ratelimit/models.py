"""Data models for rate limiting rules, results, and serialized limiter state."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    """Configuration for a named limiter in a cluster."""

    key: str
    algorithm: str
    capacity: int
    refill_rate: float = 0.0
    window_seconds: float = 0.0

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError("Rule key must be non-empty")
        if self.capacity <= 0:
            raise ValueError("Rule capacity must be positive")
        if self.algorithm == "token_bucket":
            if self.refill_rate < 0:
                raise ValueError("refill_rate must be non-negative")
        elif self.algorithm == "sliding_window":
            if self.window_seconds <= 0:
                raise ValueError("window_seconds must be positive")
        else:
            raise ValueError(f"Unsupported algorithm: {self.algorithm!r}")


@dataclass(frozen=True)
class AcquireResult:
    """Outcome of a single-key or multi-key acquisition attempt."""

    allowed: bool
    remaining: float
    retry_after: float
    rejected_key: str | None = None


@dataclass(frozen=True)
class BucketState:
    """Snapshot of a TokenBucket's mutable fields."""

    tokens: float
    last_refill: float


@dataclass(frozen=True)
class WindowState:
    """Snapshot of a SlidingWindowLimiter's mutable fields."""

    timestamps: tuple[float, ...]
