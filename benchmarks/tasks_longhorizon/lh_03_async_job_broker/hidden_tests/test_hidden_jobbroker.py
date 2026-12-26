"""Hidden regression and edge-case tests for priority job broker."""

import pytest

from jobbroker import (
    BackoffPolicy,
    JobBroker,
    JobState,
    ManualClock,
    RetryPolicy,
    StaleLeaseError,
    WorkerPool,
    WorkerSession,
)


def test_expired_lease_cannot_be_renewed_acked_or_nacked_even_before_reap():
    clock = ManualClock(500.0)
    broker = JobBroker(
        clock=clock,
        default_lease_sec=10.0,
        default_retry_policy=RetryPolicy(max_retries=2, base_delay_sec=0.0),
    )
    job = broker.enqueue({"k": 1}, job_id="exp-1")
    _, lease = broker.claim("w1")

    # Advance exactly to lease expiry boundary (510.0) WITHOUT calling reap_expired
    clock.advance(10.0)
    with pytest.raises(StaleLeaseError):
        broker.renew_lease(job.job_id, "w1", lease.token)
    with pytest.raises(StaleLeaseError):
        broker.ack(job.job_id, "w1", lease.token)
    with pytest.raises(StaleLeaseError):
        broker.nack(job.job_id, "w1", lease.token)


def test_wrong_worker_or_wrong_token_rejected_on_all_lease_ops():
    clock = ManualClock(100.0)
    broker = JobBroker(clock=clock, default_lease_sec=20.0)
    job = broker.enqueue({"k": 2}, job_id="tok-1")
    _, lease = broker.claim("w1")

    # Wrong worker with right token
    with pytest.raises(StaleLeaseError):
        broker.ack(job.job_id, "w2", lease.token)
    with pytest.raises(StaleLeaseError):
        broker.nack(job.job_id, "w2", lease.token)
    with pytest.raises(StaleLeaseError):
        broker.renew_lease(job.job_id, "w2", lease.token)

    # Right worker with wrong token
    with pytest.raises(StaleLeaseError):
        broker.ack(job.job_id, "w1", lease.token + "-tampered")
    with pytest.raises(StaleLeaseError):
        broker.nack(job.job_id, "w1", lease.token + "-tampered")
    with pytest.raises(StaleLeaseError):
        broker.renew_lease(job.job_id, "w1", lease.token + "-tampered")

    # Legitimate renew before expiry succeeds and extends deadline
    clock.advance(15.0)
    renewed = broker.renew_lease(job.job_id, "w1", lease.token, extend_sec=20.0)
    assert renewed.expires_at == 135.0
    assert renewed.renewals == 1
    clock.advance(18.0)
    done = broker.ack(job.job_id, "w1", lease.token, result="ok")
    assert done.state == JobState.COMPLETED


def test_stale_worker_nack_cannot_abort_new_worker_lease():
    clock = ManualClock(0.0)
    broker = JobBroker(
        clock=clock,
        default_lease_sec=5.0,
        default_retry_policy=RetryPolicy(max_retries=2, base_delay_sec=0.0),
    )
    job = broker.enqueue({"x": 1}, job_id="race-nack")
    _, lease1 = broker.claim("w1")
    clock.advance(6.0)
    _, lease2 = broker.claim("w2")

    with pytest.raises(StaleLeaseError):
        broker.nack(job.job_id, "w1", lease1.token, reason="stale timeout")

    assert broker.storage.get_job(job.job_id).state == JobState.RUNNING
    assert broker.storage.get_lease(job.job_id).token == lease2.token


def test_zero_max_retries_moves_to_dlq_after_single_attempt():
    clock = ManualClock(0.0)
    policy = RetryPolicy(max_retries=0, base_delay_sec=5.0)
    broker = JobBroker(clock=clock, default_lease_sec=5.0, default_retry_policy=policy)
    job = broker.enqueue({"once": True}, job_id="once-1")

    _, lease = broker.claim("w1")
    broker.nack(job.job_id, "w1", lease.token, reason="fatal")
    assert job.attempts == 1
    assert job.state == JobState.DEAD_LETTER
    assert len(broker.dead_letters()) == 1

    # Replay from DLQ resets attempts and allows one fresh attempt
    broker.replay_dlq("once-1")
    _, lease2 = broker.claim("w1")
    assert job.attempts == 1
    broker.ack(job.job_id, "w1", lease2.token, result="recovered")
    assert job.state == JobState.COMPLETED
    assert broker.dead_letters() == []


def test_reap_expired_respects_max_retries_and_backoff_schedule():
    clock = ManualClock(0.0)
    policy = RetryPolicy(max_retries=2, base_delay_sec=4.0, multiplier=3.0, max_delay_sec=10.0)
    broker = JobBroker(clock=clock, default_lease_sec=5.0, default_retry_policy=policy)
    job = broker.enqueue({"work": "slow"}, job_id="reap-1")

    # Attempt 1 -> expires at t=5 -> retry #1 delay = 4.0 -> available at t=9
    broker.claim("w1")
    clock.advance(5.0)
    reaped1 = broker.reap_expired()
    assert len(reaped1) == 1
    assert job.state == JobState.PENDING
    assert job.available_at == 9.0

    # Not claimable at t=8.9
    clock.set(8.9)
    assert broker.claim("w2") is None

    # Attempt 2 at t=9 -> expires at t=14 -> retry #2 delay = min(12, 10) = 10 -> available at t=24
    clock.set(9.0)
    broker.claim("w2")
    clock.advance(5.0)
    broker.reap_expired()
    assert job.state == JobState.PENDING
    assert job.available_at == 24.0

    # Attempt 3 at t=24 -> expires at t=29 -> max_retries=2 exhausted -> DEAD_LETTER
    clock.set(24.0)
    broker.claim("w3")
    clock.advance(5.0)
    broker.reap_expired()
    assert job.state == JobState.DEAD_LETTER
    assert job.attempts == 3


def test_priority_ordering_and_worker_pool_drain():
    clock = ManualClock(0.0)
    broker = JobBroker(clock=clock, default_lease_sec=10.0)
    broker.enqueue({"name": "low"}, priority=30, job_id="j-low")
    broker.enqueue({"name": "high"}, priority=1, job_id="j-high")
    broker.enqueue({"name": "mid"}, priority=10, job_id="j-mid")

    order = []
    pool = WorkerPool(broker, [WorkerSession(broker, "w1"), WorkerSession(broker, "w2")])
    count = pool.drain_ready(lambda job, _lease: order.append(job.payload["name"]))
    assert count == 3
    assert order == ["high", "mid", "low"]
    assert BackoffPolicy(RetryPolicy(max_retries=3, base_delay_sec=2.0, multiplier=2.0, max_delay_sec=5.0)).schedule_preview() == [2.0, 4.0, 5.0]
