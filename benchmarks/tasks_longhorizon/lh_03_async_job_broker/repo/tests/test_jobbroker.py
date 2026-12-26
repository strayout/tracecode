"""Visible tests for priority job broker."""

import pytest

from jobbroker import (
    BackoffPolicy,
    JobBroker,
    JobState,
    ManualClock,
    RetryPolicy,
    StaleLeaseError,
)


def test_stale_worker_ack_cannot_complete_reclaimed_job():
    clock = ManualClock(1000.0)
    policy = RetryPolicy(max_retries=2, base_delay_sec=0.0)
    broker = JobBroker(clock=clock, default_lease_sec=10.0, default_retry_policy=policy)
    job = broker.enqueue({"task": "invoice"}, job_id="inv-1")

    j1, lease_a = broker.claim("worker-a")
    assert j1.job_id == job.job_id
    assert lease_a.attempt == 1

    # Lease expires -> worker-b claims the retried job
    clock.advance(12.0)
    j2, lease_b = broker.claim("worker-b")
    assert j2.job_id == job.job_id
    assert lease_b.attempt == 2
    assert lease_b.token != lease_a.token

    # Stale worker-a tries to ack or renew -> MUST raise StaleLeaseError
    with pytest.raises(StaleLeaseError):
        broker.ack(job.job_id, "worker-a", lease_a.token, result="stale")

    with pytest.raises(StaleLeaseError):
        broker.renew_lease(job.job_id, "worker-a", lease_a.token, extend_sec=10.0)

    # Worker-b still owns the running job and can complete it cleanly
    assert broker.storage.get_job(job.job_id).state == JobState.RUNNING
    done = broker.ack(job.job_id, "worker-b", lease_b.token, result="fresh-ok")
    assert done.state == JobState.COMPLETED
    assert done.result == "fresh-ok"


def test_dlq_allows_full_max_retries_after_initial_attempt():
    clock = ManualClock(0.0)
    policy = RetryPolicy(max_retries=3, base_delay_sec=5.0, multiplier=2.0, max_delay_sec=30.0)
    broker = JobBroker(clock=clock, default_lease_sec=10.0, default_retry_policy=policy)
    job = broker.enqueue({"op": "sync"}, job_id="sync-1")

    observed_delays = []
    for expected_attempt in range(1, 5):
        claimed = broker.claim("w1")
        assert claimed is not None, f"Expected attempt {expected_attempt} to be claimable"
        j, lease = claimed
        assert j.attempts == expected_attempt
        before = clock.now()
        broker.nack(j.job_id, "w1", lease.token, reason=f"err-{expected_attempt}")
        if expected_attempt <= 3:
            assert j.state == JobState.PENDING
            delay = round(j.available_at - before, 4)
            observed_delays.append(delay)
            clock.advance(delay)
        else:
            assert j.state == JobState.DEAD_LETTER

    assert observed_delays == [5.0, 10.0, 20.0]
    assert [j.job_id for j in broker.dead_letters()] == ["sync-1"]


def test_backoff_jitter_never_exceeds_max_delay():
    policy = RetryPolicy(max_retries=5, base_delay_sec=10.0, multiplier=2.0, max_delay_sec=25.0, jitter_ratio=0.5)
    bp = BackoffPolicy(policy)
    for r in range(1, 6):
        for idx in range(20):
            d = bp.compute_delay(r, job_id=f"j-{idx}")
            assert 0.0 <= d <= 25.0
