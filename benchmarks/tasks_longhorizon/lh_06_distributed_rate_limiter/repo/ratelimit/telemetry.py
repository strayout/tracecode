"""Telemetry recorder and verbose diagnostic dump formatter."""

from __future__ import annotations

from collections import Counter

from ratelimit.models import TelemetryRecord


class TelemetryCollector:
    """Collects rate-limit decisions and renders diagnostic telemetry dumps."""

    def __init__(self) -> None:
        self._records: list[TelemetryRecord] = []

    def record(self, item: TelemetryRecord) -> None:
        self._records.append(item)

    @property
    def records(self) -> list[TelemetryRecord]:
        return list(self._records)

    def summary_counts(self) -> dict[str, int]:
        allowed = sum(1 for r in self._records if r.allowed)
        rejected = len(self._records) - allowed
        return {
            "total": len(self._records),
            "allowed": allowed,
            "rejected": rejected,
        }

    def rejections_by_tier(self) -> dict[str, int]:
        counts: Counter[str] = Counter()
        for r in self._records:
            if not r.allowed and r.rejected_tier:
                counts[r.rejected_tier] += 1
        return dict(sorted(counts.items()))

    def format_verbose_dump(self) -> str:
        counts = self.summary_counts()
        rej = self.rejections_by_tier()
        lines: list[str] = [
            "=== RATE LIMITER TELEMETRY DUMP ===",
            f"Total={counts['total']} Allowed={counts['allowed']} Rejected={counts['rejected']} ByTier={rej}",
            "-" * 100,
        ]
        for idx, rec in enumerate(self._records, start=1):
            verdict = "ALLOW" if rec.allowed else f"DENY({rec.rejected_tier})"
            path_str = "/".join(rec.path)
            rem_str = ", ".join(f"{k}={v:.3f}" for k, v in sorted(rec.remaining_snapshot.items()))
            lines.append(
                f"[{idx:04d}] t={rec.timestamp_ms:08d}ms path={path_str:<32} "
                f"cost={rec.cost:<2} verdict={verdict:<14} retry={rec.retry_after_ms:05d}ms rem=[{rem_str}]"
            )
        lines.append("-" * 100)
        return "\n".join(lines)

    def tenant_breakdown(self) -> dict[str, dict[str, int]]:
        """Aggregate allowed/rejected counts and total cost per top-level tenant key."""
        stats: dict[str, dict[str, int]] = {}
        for rec in self._records:
            tenant = rec.path[0] if rec.path else "unknown"
            entry = stats.setdefault(
                tenant,
                {"requests": 0, "allowed": 0, "rejected": 0, "cost_allowed": 0, "cost_rejected": 0},
            )
            entry["requests"] += 1
            if rec.allowed:
                entry["allowed"] += 1
                entry["cost_allowed"] += rec.cost
            else:
                entry["rejected"] += 1
                entry["cost_rejected"] += rec.cost
        return dict(sorted(stats.items()))

    def max_retry_after_ms(self, *, tier: str | None = None) -> int:
        """Return the highest retry_after_ms observed across rejected events."""
        values = [
            rec.retry_after_ms
            for rec in self._records
            if not rec.allowed and (tier is None or rec.rejected_tier == tier)
        ]
        return max(values) if values else 0

    def window_slice(self, start_ms: int, end_ms: int) -> list[TelemetryRecord]:
        """Return records whose timestamp falls within [start_ms, end_ms]."""
        return [
            rec
            for rec in self._records
            if start_ms <= rec.timestamp_ms <= end_ms
        ]

    def export_rows(self) -> list[dict[str, object]]:
        """Convert recorded telemetry events into flat JSON-serializable dicts."""
        return [
            {
                "timestamp_ms": rec.timestamp_ms,
                "path": "/".join(rec.path),
                "cost": rec.cost,
                "allowed": rec.allowed,
                "rejected_tier": rec.rejected_tier,
                "retry_after_ms": rec.retry_after_ms,
                "remaining": dict(rec.remaining_snapshot),
            }
            for rec in self._records
        ]

    def clear(self) -> None:
        self._records.clear()
