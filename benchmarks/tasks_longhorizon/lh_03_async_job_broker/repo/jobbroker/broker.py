"""Core priority job broker with lease management, reaping, retries, and DLQ."""

from __future__ import annotations

import itertools
from typing import Any

from jobbroker.backoff import BackoffPolicy
from jobbroker.clock import Clock, ManualClock
from jobbroker.models import (
    BrokerMetrics,
    Job,
    JobState,
    Lease,
    RetryPolicy,
    StaleLeaseError,
    WorkerRecord,
)
from jobbroker.storage import JobStorage


class JobBroker:
    """Coordinates prioritized job claiming, lease renewal, retry backoff, and DLQ."""

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        storage: JobStorage | None = None,
        default_lease_sec: float = 30.0,
        default_retry_policy: RetryPolicy | None = None,
    ) -> None:
        self.clock: Clock = clock if clock is not None else ManualClock()
        self.storage: JobStorage = storage if storage is not None else JobStorage()
        self.default_lease_sec = float(default_lease_sec)
        self.default_retry_policy = default_retry_policy or RetryPolicy()
        self._job_seq = itertools.count(1)
        self._lease_seq = itertools.count(1)
        self._total_reaped = 0
        self._total_retries_scheduled = 0

    def register_worker(self, worker_id: str, queues: tuple[str, ...] = ("default",)) -> WorkerRecord:
        now = self.clock.now()
        rec = WorkerRecord(
            worker_id=worker_id,
            queues=tuple(queues),
            registered_at=now,
            last_heartbeat_at=now,
        )
        self.storage.put_worker(rec)
        return rec

    def enqueue(
        self,
        payload: dict[str, Any],
        *,
        queue: str = "default",
        priority: int = 10,
        delay_sec: float = 0.0,
        retry_policy: RetryPolicy | None = None,
        job_id: str | None = None,
    ) -> Job:
        now = self.clock.now()
        jid = job_id or f"job-{next(self._job_seq):06d}"
        if self.storage.has_job(jid):
            raise ValueError(f"Duplicate job_id: {jid}")
        job = Job(
            job_id=jid,
            queue=queue,
            payload=dict(payload),
            priority=priority,
            state=JobState.PENDING,
            retry_policy=retry_policy or self.default_retry_policy,
            created_at=now,
            available_at=now + max(0.0, float(delay_sec)),
            updated_at=now,
        )
        job.history.append(f"enqueued@{now:.2f}")
        self.storage.put_job(job)
        return job

    def claim(
        self,
        worker_id: str,
        *,
        queues: tuple[str, ...] | None = None,
        lease_sec: float | None = None,
        auto_reap: bool = True,
    ) -> tuple[Job, Lease] | None:
        if auto_reap:
            self.reap_expired()

        now = self.clock.now()
        worker = self.storage.get_worker(worker_id)
        if worker is None:
            worker = self.register_worker(worker_id, queues=queues or ("default",))
        else:
            worker.last_heartbeat_at = now

        q_filter = set(queues) if queues is not None else set(worker.queues)
        candidates = self.storage.ready_candidates(q_filter, now)
        if not candidates:
            return None

        job = candidates[0]
        job.state = JobState.RUNNING
        job.attempts += 1
        job.updated_at = now
        ttl = self.default_lease_sec if lease_sec is None else float(lease_sec)
        token = f"lease-{job.job_id}-a{job.attempts}-{next(self._lease_seq):06d}"
        lease = Lease(
            job_id=job.job_id,
            worker_id=worker_id,
            token=token,
            attempt=job.attempts,
            acquired_at=now,
            expires_at=now + ttl,
        )
        job.history.append(f"claimed:{worker_id}:a{job.attempts}@{now:.2f}")
        self.storage.set_lease(lease)
        worker.claimed_count += 1
        return job, lease

    def renew_lease(
        self,
        job_id: str,
        worker_id: str,
        lease_token: str,
        *,
        extend_sec: float | None = None,
    ) -> Lease:
        now = self.clock.now()
        job = self.storage.get_job(job_id)
        lease = self.storage.get_lease(job_id)
        if lease is None or job.state != JobState.RUNNING:
            raise StaleLeaseError(f"No active lease for job {job_id}")
        ttl = self.default_lease_sec if extend_sec is None else float(extend_sec)
        lease.expires_at = now + ttl
        lease.renewals += 1
        job.updated_at = now
        job.history.append(f"renewed:{worker_id}@{now:.2f}")
        worker = self.storage.get_worker(worker_id)
        if worker is not None:
            worker.last_heartbeat_at = now
        return lease

    def ack(
        self,
        job_id: str,
        worker_id: str,
        lease_token: str,
        *,
        result: Any = None,
    ) -> Job:
        now = self.clock.now()
        job = self.storage.get_job(job_id)
        if job.state != JobState.RUNNING:
            raise StaleLeaseError(f"Job {job_id} is not running (state={job.state.value})")
        self.storage.remove_lease(job_id)
        job.state = JobState.COMPLETED
        job.result = result
        job.updated_at = now
        job.history.append(f"acked:{worker_id}@{now:.2f}")
        worker = self.storage.get_worker(worker_id)
        if worker is not None:
            worker.completed_count += 1
        return job

    def _schedule_retry_or_dlq(self, job: Job, reason: str, now: float) -> Job:
        job.last_error = reason
        job.updated_at = now
        if job.attempts >= job.retry_policy.max_retries:
            job.state = JobState.DEAD_LETTER
            job.history.append(f"dlq:{reason}@{now:.2f}")
            self.storage.push_dlq(job.job_id)
            return job

        retry_number = job.attempts
        delay = BackoffPolicy(job.retry_policy).compute_delay(retry_number, job_id=job.job_id)
        job.state = JobState.PENDING
        job.available_at = now + delay
        job.history.append(f"retry#{retry_number}:delay={delay:.2f}@{now:.2f}")
        self._total_retries_scheduled += 1
        return job

    def nack(
        self,
        job_id: str,
        worker_id: str,
        lease_token: str,
        *,
        reason: str = "worker_error",
    ) -> Job:
        now = self.clock.now()
        job = self.storage.get_job(job_id)
        if job.state != JobState.RUNNING:
            raise StaleLeaseError(f"Job {job_id} is not running (state={job.state.value})")
        self.storage.remove_lease(job_id)
        worker = self.storage.get_worker(worker_id)
        if worker is not None:
            worker.failed_count += 1
        return self._schedule_retry_or_dlq(job, reason, now)

    def reap_expired(self) -> list[Job]:
        """Reclaim all expired leases and reschedule or dead-letter their jobs."""
        now = self.clock.now()
        reaped: list[Job] = []
        for lease in list(self.storage.active_leases()):
            if lease.is_expired(now):
                self.storage.remove_lease(lease.job_id)
                job = self.storage.get_job(lease.job_id)
                if job.state == JobState.RUNNING:
                    self._total_reaped += 1
                    self._schedule_retry_or_dlq(job, "lease_expired", now)
                    reaped.append(job)
        return reaped

    def replay_dlq(self, job_id: str, *, reset_attempts: bool = True) -> Job:
        """Move a dead-lettered job back to PENDING for reprocessing."""
        now = self.clock.now()
        job = self.storage.get_job(job_id)
        if job.state != JobState.DEAD_LETTER:
            raise ValueError(f"Job {job_id} is not in dead_letter state")
        self.storage.remove_dlq(job_id)
        if reset_attempts:
            job.attempts = 0
        job.state = JobState.PENDING
        job.available_at = now
        job.updated_at = now
        job.history.append(f"replayed_from_dlq@{now:.2f}")
        return job

    def dead_letters(self, queue: str | None = None) -> list[Job]:
        return self.storage.list_dlq(queue=queue)

    def metrics(self) -> BrokerMetrics:
        now = self.clock.now()
        ready = delayed = running = completed = dlq = 0
        for job in self.storage.all_jobs():
            if job.state == JobState.PENDING:
                if job.available_at <= now:
                    ready += 1
                else:
                    delayed += 1
            elif job.state == JobState.RUNNING:
                running += 1
            elif job.state == JobState.COMPLETED:
                completed += 1
            elif job.state == JobState.DEAD_LETTER:
                dlq += 1
        return BrokerMetrics(
            pending_ready=ready,
            pending_delayed=delayed,
            running=running,
            completed=completed,
            dead_letter=dlq,
            active_leases=len(self.storage.active_leases()),
            total_reaped=self._total_reaped,
            total_retries_scheduled=self._total_retries_scheduled,
        )
