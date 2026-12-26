"""Domain models and exceptions for the job broker."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class JobState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    DEAD_LETTER = "dead_letter"
    CANCELLED = "cancelled"


class LeaseError(RuntimeError):
    """Base error for lease lifecycle violations."""


class StaleLeaseError(LeaseError):
    """Raised when a worker presents an expired, unknown, or superseded lease token."""


class JobNotFoundError(KeyError):
    """Raised when referencing a job ID that does not exist."""


@dataclass(frozen=True)
class RetryPolicy:
    """Retry budget and backoff configuration attached to a job."""

    max_retries: int = 3
    base_delay_sec: float = 5.0
    multiplier: float = 2.0
    max_delay_sec: float = 60.0
    jitter_ratio: float = 0.0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if self.base_delay_sec < 0:
            raise ValueError("base_delay_sec must be non-negative")
        if self.multiplier < 1.0:
            raise ValueError("multiplier must be >= 1.0")
        if self.max_delay_sec < 0:
            raise ValueError("max_delay_sec must be non-negative")
        if not (0.0 <= self.jitter_ratio <= 1.0):
            raise ValueError("jitter_ratio must be in [0.0, 1.0]")


@dataclass
class Job:
    """Queued work item with priority, schedule timestamp, and attempt tracking."""

    job_id: str
    queue: str
    payload: dict[str, Any]
    priority: int = 10
    state: JobState = JobState.PENDING
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    created_at: float = 0.0
    available_at: float = 0.0
    updated_at: float = 0.0
    attempts: int = 0
    last_error: str | None = None
    result: Any = None
    history: list[str] = field(default_factory=list)

    def is_ready(self, now: float) -> bool:
        return self.state == JobState.PENDING and self.available_at <= now


@dataclass
class Lease:
    """Time-bounded ownership grant issued to a worker for a single attempt."""

    job_id: str
    worker_id: str
    token: str
    attempt: int
    acquired_at: float
    expires_at: float
    renewals: int = 0

    def is_expired(self, now: float) -> bool:
        return now >= self.expires_at


@dataclass
class WorkerRecord:
    """Metadata and counters tracked for a registered worker."""

    worker_id: str
    queues: tuple[str, ...]
    registered_at: float
    last_heartbeat_at: float
    claimed_count: int = 0
    completed_count: int = 0
    failed_count: int = 0


@dataclass(frozen=True)
class BrokerMetrics:
    """Point-in-time snapshot of broker queue depths and totals."""

    pending_ready: int
    pending_delayed: int
    running: int
    completed: int
    dead_letter: int
    active_leases: int
    total_reaped: int
    total_retries_scheduled: int
