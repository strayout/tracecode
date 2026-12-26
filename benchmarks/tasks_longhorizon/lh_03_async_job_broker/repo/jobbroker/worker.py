"""Worker session and pool abstractions built on top of JobBroker."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from jobbroker.broker import JobBroker
from jobbroker.models import Job, Lease, StaleLeaseError

JobHandler = Callable[[Job, Lease], Any]


class WorkerSession:
    """Represents a single worker polling and acknowledging jobs from a broker."""

    def __init__(
        self,
        broker: JobBroker,
        worker_id: str,
        *,
        queues: tuple[str, ...] = ("default",),
        lease_sec: float | None = None,
    ) -> None:
        self.broker = broker
        self.worker_id = worker_id
        self.queues = tuple(queues)
        self.lease_sec = lease_sec
        self.broker.register_worker(worker_id, queues=self.queues)
        self.stale_errors: int = 0

    def poll_once(self, handler: JobHandler) -> tuple[Job, bool] | None:
        claimed = self.broker.claim(
            self.worker_id,
            queues=self.queues,
            lease_sec=self.lease_sec,
        )
        if claimed is None:
            return None
        job, lease = claimed
        try:
            outcome = handler(job, lease)
        except Exception as exc:
            try:
                self.broker.nack(
                    job.job_id,
                    self.worker_id,
                    lease.token,
                    reason=f"{type(exc).__name__}: {exc}",
                )
            except StaleLeaseError:
                self.stale_errors += 1
            return job, False

        try:
            self.broker.ack(job.job_id, self.worker_id, lease.token, result=outcome)
            return job, True
        except StaleLeaseError:
            self.stale_errors += 1
            return job, False

    def heartbeat(self, lease: Lease, extend_sec: float | None = None) -> Lease:
        return self.broker.renew_lease(
            lease.job_id,
            self.worker_id,
            lease.token,
            extend_sec=extend_sec or self.lease_sec,
        )


class WorkerPool:
    """Drains ready work across multiple WorkerSessions in round-robin order."""

    def __init__(self, broker: JobBroker, sessions: list[WorkerSession]) -> None:
        self.broker = broker
        self.sessions = list(sessions)

    def drain_ready(self, handler: JobHandler, *, max_jobs: int = 100) -> int:
        processed = 0
        if not self.sessions:
            return 0
        idx = 0
        idle_streak = 0
        while processed < max_jobs and idle_streak < len(self.sessions):
            sess = self.sessions[idx % len(self.sessions)]
            idx += 1
            res = sess.poll_once(handler)
            if res is None:
                idle_streak += 1
            else:
                idle_streak = 0
                processed += 1
        return processed
