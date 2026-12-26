"""Indexed in-memory storage for jobs, active leases, DLQ, and workers."""

from __future__ import annotations

from jobbroker.models import Job, JobNotFoundError, JobState, Lease, WorkerRecord


class JobStorage:
    """Holds job records, active leases, and dead-letter ordering."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._leases: dict[str, Lease] = {}
        self._dlq_order: list[str] = []
        self._workers: dict[str, WorkerRecord] = {}

    def put_job(self, job: Job) -> None:
        self._jobs[job.job_id] = job

    def get_job(self, job_id: str) -> Job:
        job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Unknown job_id: {job_id}")
        return job

    def has_job(self, job_id: str) -> bool:
        return job_id in self._jobs

    def all_jobs(self) -> list[Job]:
        return list(self._jobs.values())

    def ready_candidates(self, queues: set[str] | None, now: float) -> list[Job]:
        """Return ready pending jobs sorted by (priority ASC, available_at ASC, created_at ASC, job_id ASC)."""
        items = [
            job
            for job in self._jobs.values()
            if job.is_ready(now) and (queues is None or job.queue in queues)
        ]
        items.sort(key=lambda j: (j.priority, j.available_at, j.created_at, j.job_id))
        return items

    def set_lease(self, lease: Lease) -> None:
        self._leases[lease.job_id] = lease

    def get_lease(self, job_id: str) -> Lease | None:
        return self._leases.get(job_id)

    def remove_lease(self, job_id: str) -> Lease | None:
        return self._leases.pop(job_id, None)

    def active_leases(self) -> list[Lease]:
        return list(self._leases.values())

    def push_dlq(self, job_id: str) -> None:
        if job_id not in self._dlq_order:
            self._dlq_order.append(job_id)

    def remove_dlq(self, job_id: str) -> None:
        if job_id in self._dlq_order:
            self._dlq_order.remove(job_id)

    def list_dlq(self, queue: str | None = None) -> list[Job]:
        result: list[Job] = []
        for jid in self._dlq_order:
            job = self._jobs.get(jid)
            if job is None or job.state != JobState.DEAD_LETTER:
                continue
            if queue is None or job.queue == queue:
                result.append(job)
        return result

    def put_worker(self, record: WorkerRecord) -> None:
        self._workers[record.worker_id] = record

    def get_worker(self, worker_id: str) -> WorkerRecord | None:
        return self._workers.get(worker_id)

    def all_workers(self) -> list[WorkerRecord]:
        return list(self._workers.values())
