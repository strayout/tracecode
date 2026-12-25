"""Aggregation utilities for UTC-normalized log events."""

from __future__ import annotations

from collections import Counter
from typing import Iterable

from logpipe.models import LogEvent, SummaryReport
from logpipe.timestamps import format_utc_iso

ERROR_LEVELS = frozenset({"ERROR", "CRITICAL"})


def aggregate_events(
    events: Iterable[LogEvent],
    *,
    service: str | None = None,
    min_level: str | None = None,
    start_epoch_ms: int | None = None,
    end_epoch_ms: int | None = None,
) -> SummaryReport:
    """Filter, sort chronologically by UTC epoch, and summarize log events."""
    level_rank = {
        "TRACE": 0,
        "DEBUG": 1,
        "INFO": 2,
        "WARN": 3,
        "ERROR": 4,
        "CRITICAL": 5,
    }
    threshold = level_rank.get(min_level.upper(), 0) if min_level else None

    filtered: list[LogEvent] = []
    for ev in events:
        if service is not None and ev.service != service:
            continue
        if threshold is not None and level_rank.get(ev.level, 0) < threshold:
            continue
        if start_epoch_ms is not None and ev.epoch_ms < start_epoch_ms:
            continue
        if end_epoch_ms is not None and ev.epoch_ms > end_epoch_ms:
            continue
        filtered.append(ev)

    filtered.sort(key=lambda e: (e.epoch_ms, e.line_no))

    level_counts = dict(sorted(Counter(e.level for e in filtered).items()))
    service_counts = dict(sorted(Counter(e.service for e in filtered).items()))
    minute_buckets = dict(
        sorted(Counter(e.timestamp_utc.strftime("%Y-%m-%dT%H:%MZ") for e in filtered).items())
    )
    error_count = sum(1 for e in filtered if e.level in ERROR_LEVELS)
    tb_count = sum(1 for e in filtered if e.traceback)
    total = len(filtered)
    rate = round(error_count / total, 4) if total else 0.0

    return SummaryReport(
        total_events=total,
        level_counts=level_counts,
        service_counts=service_counts,
        minute_buckets=minute_buckets,
        error_count=error_count,
        error_rate=rate,
        events_with_traceback=tb_count,
        first_event_utc=format_utc_iso(filtered[0].timestamp_utc) if filtered else None,
        last_event_utc=format_utc_iso(filtered[-1].timestamp_utc) if filtered else None,
        ordered_events=filtered,
    )
