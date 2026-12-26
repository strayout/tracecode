"""Configuration and decision models for rate limiters and telemetry."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class TokenBucketConfig:
    """Parameters for a token bucket limiter."""

    capacity: int
    refill_per_sec: float

    def __post_init__(self) -> None:
        if self.capacity <= 0:
            raise ValueError("capacity must be positive")
        if self.refill_per_sec <= 0:
            raise ValueError("refill_per_sec must be positive")


@dataclass(frozen=True)
class SlidingWindowConfig:
    """Parameters for a sliding-window limiter."""

    limit: int
    window_ms: int

    def __post_init__(self) -> None:
        if self.limit <= 0:
            raise ValueError("limit must be positive")
        if self.window_ms <= 0:
            raise ValueError("window_ms must be positive")


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of a single or hierarchical quota check."""

    allowed: bool
    remaining: float
    limit: int
    retry_after_ms: int = 0
    rejected_tier: str | None = None
    tier_remaining: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class BucketSnapshot:
    """Inspectable diagnostic view of a bucket's state."""

    key: str
    tokens: float
    capacity: int
    refill_per_sec: float
    last_refill_ms: int


@dataclass(frozen=True)
class TelemetryRecord:
    """Recorded admission or rejection event for metrics dumps."""

    timestamp_ms: int
    path: tuple[str, ...]
    cost: int
    allowed: bool
    rejected_tier: str | None
    retry_after_ms: int
    remaining_snapshot: dict[str, float]
