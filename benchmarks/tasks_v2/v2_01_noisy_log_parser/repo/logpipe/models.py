"""Data models for structured log events and aggregation reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(slots=True)
class LogEvent:
    """Single parsed log event normalized to UTC."""

    timestamp_utc: datetime
    epoch_ms: int
    level: str
    service: str
    message: str
    raw_timestamp: str
    traceback: str = ""
    line_no: int = 0


@dataclass(slots=True)
class SummaryReport:
    """Aggregated summary over a batch of normalized log events."""

    total_events: int
    level_counts: dict[str, int] = field(default_factory=dict)
    service_counts: dict[str, int] = field(default_factory=dict)
    minute_buckets: dict[str, int] = field(default_factory=dict)
    error_count: int = 0
    error_rate: float = 0.0
    events_with_traceback: int = 0
    first_event_utc: str | None = None
    last_event_utc: str | None = None
    ordered_events: list[LogEvent] = field(default_factory=list)
