"""High-level parsing, aggregation, and report formatting pipeline."""

from __future__ import annotations

from typing import Iterable

from logpipe.aggregator import aggregate_events
from logpipe.models import SummaryReport
from logpipe.parser import parse_lines


def parse_and_aggregate(
    lines: Iterable[str],
    *,
    service: str | None = None,
    min_level: str | None = None,
    start_epoch_ms: int | None = None,
    end_epoch_ms: int | None = None,
    strict: bool = False,
) -> SummaryReport:
    """Parse raw lines and return an aggregated UTC SummaryReport."""
    events = parse_lines(lines, strict=strict)
    return aggregate_events(
        events,
        service=service,
        min_level=min_level,
        start_epoch_ms=start_epoch_ms,
        end_epoch_ms=end_epoch_ms,
    )


def format_report(report: SummaryReport) -> str:
    """Render a compact human-readable report."""
    lines = [
        f"total={report.total_events}",
        f"errors={report.error_count} rate={report.error_rate:.4f}",
        f"tracebacks={report.events_with_traceback}",
        f"window={report.first_event_utc or 'none'}..{report.last_event_utc or 'none'}",
    ]
    if report.minute_buckets:
        buckets = ", ".join(f"{k}:{v}" for k, v in report.minute_buckets.items())
        lines.append(f"buckets={buckets}")
    return "\n".join(lines)
