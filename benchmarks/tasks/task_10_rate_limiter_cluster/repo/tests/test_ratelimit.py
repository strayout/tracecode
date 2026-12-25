from ratelimit import ManualClock, RateLimiterCluster, Rule, SlidingWindowLimiter, TokenBucket


def test_token_bucket_fractional_refill_accumulates():
    clock = ManualClock(0.0)
    bucket = TokenBucket(capacity=2, refill_rate=2.0, clock=clock)
    assert bucket.acquire(2).allowed is True
    assert bucket.acquire(1).allowed is False

    # Four ticks of 0.125s at 2.0 tokens/sec -> 1.0 token total
    for _ in range(4):
        clock.advance(0.125)
        bucket.available()

    assert bucket.acquire(1).allowed is True


def test_token_bucket_clamps_to_capacity():
    clock = ManualClock(0.0)
    bucket = TokenBucket(capacity=5, refill_rate=10.0, clock=clock)
    clock.advance(60.0)
    assert bucket.available() == 5.0


def test_sliding_window_exact_boundary_expires():
    clock = ManualClock(10.0)
    limiter = SlidingWindowLimiter(capacity=1, window_seconds=5.0, clock=clock)
    assert limiter.acquire().allowed is True
    clock.advance(5.0)
    assert limiter.acquire().allowed is True


def test_cluster_atomic_multi_key_rollback():
    clock = ManualClock(0.0)
    cluster = RateLimiterCluster(clock)
    cluster.add_rule(Rule(key="user", algorithm="token_bucket", capacity=2, refill_rate=0.0))
    cluster.add_rule(Rule(key="global", algorithm="token_bucket", capacity=1, refill_rate=0.0))

    assert cluster.acquire("global").allowed is True
    res = cluster.acquire_all(["user", "global"])
    assert res.allowed is False
    assert res.rejected_key == "global"
    assert cluster.limiter("user").available() == 2.0
