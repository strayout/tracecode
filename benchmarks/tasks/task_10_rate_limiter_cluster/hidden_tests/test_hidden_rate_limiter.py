import pytest

from ratelimit import (
    ManualClock,
    RateLimiterCluster,
    Rule,
    SlidingWindowLimiter,
    TokenBucket,
    export_snapshot,
    import_snapshot,
)


def test_fractional_refill_small_steps_no_drift():
    clock = ManualClock(100.0)
    bucket = TokenBucket(capacity=3, refill_rate=1.0, clock=clock)
    assert bucket.acquire(3).allowed is True

    # 8 increments of 0.125s should refill exactly 1 token without truncating to 0
    for _ in range(7):
        clock.advance(0.125)
        assert bucket.acquire(1).allowed is False

    clock.advance(0.125)
    res = bucket.acquire(1)
    assert res.allowed is True
    assert res.remaining == pytest.approx(0.0, abs=1e-9)


def test_burst_clamping_after_idle_and_partial_consume():
    clock = ManualClock(0.0)
    bucket = TokenBucket(capacity=4, refill_rate=2.5, clock=clock)
    assert bucket.acquire(1).allowed is True
    clock.advance(100.0)
    assert bucket.available() == 4.0
    assert bucket.acquire(4).allowed is True
    assert bucket.acquire(1).allowed is False


def test_sliding_window_exact_boundary_and_retry_after():
    clock = ManualClock(0.0)
    limiter = SlidingWindowLimiter(capacity=2, window_seconds=10.0, clock=clock)

    assert limiter.acquire().allowed is True  # t=0
    clock.advance(4.0)
    assert limiter.acquire().allowed is True  # t=4
    assert limiter.available() == 0

    clock.advance(5.75)  # t=9.75 -> both t=0 and t=4 still inside (-0.25, 9.75]
    rejected = limiter.acquire()
    assert rejected.allowed is False
    assert rejected.retry_after == pytest.approx(0.25, abs=1e-6)

    clock.advance(0.25)  # t=10.0 -> t=0 is at exact boundary now - window, must expire!
    assert limiter.available() == 1
    assert limiter.acquire().allowed is True


def test_atomic_acquire_all_across_mixed_algorithms():
    clock = ManualClock(0.0)
    cluster = RateLimiterCluster(clock)
    cluster.add_rule(Rule(key="tb", algorithm="token_bucket", capacity=3, refill_rate=1.0))
    cluster.add_rule(Rule(key="sw", algorithm="sliding_window", capacity=2, window_seconds=10.0))
    cluster.add_rule(Rule(key="tight", algorithm="sliding_window", capacity=1, window_seconds=10.0))

    assert cluster.acquire("tight").allowed is True

    res = cluster.acquire_all(["tb", "sw", "tight"])
    assert res.allowed is False
    assert res.rejected_key == "tight"

    # Both tb and sw must be completely rolled back
    assert cluster.limiter("tb").available() == 3.0
    assert cluster.limiter("sw").available() == 2


def test_atomic_acquire_rollback_on_duplicate_keys_and_missing_key():
    clock = ManualClock(0.0)
    cluster = RateLimiterCluster(clock)
    cluster.add_rule(Rule(key="k1", algorithm="token_bucket", capacity=1, refill_rate=0.0))
    cluster.add_rule(Rule(key="k2", algorithm="sliding_window", capacity=2, window_seconds=5.0))

    # Acquiring k1 twice when capacity is 1 must fail and leave k1 at 1.0
    res = cluster.acquire_all(["k1", "k1"])
    assert res.allowed is False
    assert res.rejected_key == "k1"
    assert cluster.limiter("k1").available() == 1.0

    # Missing second key must raise KeyError and roll back k1 and k2
    with pytest.raises(KeyError):
        cluster.acquire_many({"k1": 1, "k2": 1, "missing": 1})
    assert cluster.limiter("k1").available() == 1.0
    assert cluster.limiter("k2").available() == 2


def test_snapshot_roundtrip_preserves_state():
    clock = ManualClock(5.0)
    cluster = RateLimiterCluster(clock)
    cluster.add_rule(Rule(key="api", algorithm="token_bucket", capacity=4, refill_rate=2.0))
    cluster.add_rule(Rule(key="burst", algorithm="sliding_window", capacity=2, window_seconds=10.0))

    assert cluster.acquire_all(["api", "burst"]).allowed is True
    snap = export_snapshot(cluster)

    clock2 = ManualClock(5.0)
    restored = import_snapshot(snap, clock2)
    assert restored.limiter("api").available() == pytest.approx(3.0)
    assert restored.limiter("burst").available() == 1
