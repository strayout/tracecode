"""Registry for managing and querying scheduled cron jobs."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Tuple

from cronsched.matcher import matches, next_run
from cronsched.models import CronExpression, ScheduledJob
from cronsched.parser import parse_cron


class JobRegistry:
    """Tracks named cron jobs and computes upcoming executions."""

    def __init__(self) -> None:
        self._jobs: Dict[str, ScheduledJob] = {}

    def register(self, name: str, schedule: str | CronExpression, callback_name: str = "") -> ScheduledJob:
        expr = schedule if isinstance(schedule, CronExpression) else parse_cron(schedule)
        job = ScheduledJob(name=name, expression=expr, callback_name=callback_name or name)
        self._jobs[name] = job
        return job

    def remove(self, name: str) -> bool:
        return self._jobs.pop(name, None) is not None

    def get(self, name: str) -> ScheduledJob | None:
        return self._jobs.get(name)

    def due_jobs(self, dt: datetime) -> List[ScheduledJob]:
        return [job for job in self._jobs.values() if matches(job.expression, dt)]

    def upcoming_runs(self, after: datetime, limit: int = 10) -> List[Tuple[datetime, str]]:
        """Return up to ``limit`` upcoming ``(run_time, job_name)`` pairs sorted chronologically."""
        if limit <= 0 or not self._jobs:
            return []
        events: List[Tuple[datetime, str]] = []
        for job in self._jobs.values():
            cursor = after
            for _ in range(limit):
                nxt = next_run(job.expression, cursor)
                events.append((nxt, job.name))
                cursor = nxt
        events.sort(key=lambda pair: (pair[0], pair[1]))
        return events[:limit]
