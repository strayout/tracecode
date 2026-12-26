"""Hidden regression and edge-case tests for distributed rate limiter."""

from ratelimit import (
    HierarchicalQuotaLimiter,
    ManualClock,
    SlidingWindowConfig,
    SlidingWindowLimiter,
    TierSpec,
    TokenBucketConfig,
    TokenBucketLimiter,
)


def test_token_bucket_fractional_refill_precision_and_retry_after():
    clock = ManualClock(0)
    # 3 tokens/sec -> 1 token every 333.333... ms
    tb = TokenBucketLimiter(TokenBucketConfig(capacity=3, refill_per_sec=3.0), clock=clock)
    assert tb.consume("k", cost=3).allowed is True

    # Advance 100ms three times -> 0.9 tokens (still < 1)
    for _ in range(3):
        clock.advance_ms(100)
        dec = tb.consume("k", cost=1)
        assert dec.allowed is False
    # After 300ms, 0.9 tokens exist; need 0.1 tokens -> ceil(0.1 / 3 * 1000) = 34ms
    assert 33 <= dec.retry_after_ms <= 35

    # Advance 34ms -> 334ms total -> >= 1.002 tokens -> allowed!
    clock.advance_ms(34)
    assert tb.consume("k", cost=1).allowed is True

    # Advance 10 full seconds -> must clamp strictly at capacity=3
    clock.advance_ms(10_000)
    assert tb.available("k") == 3.0


def test_token_bucket_high_frequency_1ms_ticks_zero_float_drift():
    clock = ManualClock(0)
    tb = TokenBucketLimiter(TokenBucketConfig(capacity=10, refill_per_sec=1.0), clock=clock)
    assert tb.consume("k", cost=10).allowed is True

    # 1000 ticks of 1ms each at 1 token/sec MUST equal exactly 1.0 token
    for _ in range(1000):
        clock.advance_ms(1)
        _ = tb.available("k")

    assert tb.consume("k", cost=1).allowed is True
    assert tb.consume("k", cost=1).allowed is False


def test_sliding_window_weighted_retry_after_and_partial_expiry():
    clock = ManualClock(0)
    sw = SlidingWindowLimiter(SlidingWindowConfig(limit=5, window_ms=1000), clock=clock)

    assert sw.consume("k", cost=2).allowed is True  # t=0, weight=2
    clock.set_ms(300)
    assert sw.consume("k", cost=2).allowed is True  # t=300, weight=2
    clock.set_ms(500)
    # Used=4, remaining=1; requesting cost=3 needs both t=0 (expires at 1000) AND t=300 (expires at 1300)
    # Wait: freeing t=0 frees 2 -> used becomes 2 -> 2+3 <= 5, so t=1000 suffices (500ms wait)!
    dec_3 = sw.consume("k", cost=3)
    assert dec_3.allowed is False
    assert dec_3.retry_after_ms == 500

    # Requesting cost=4 needs BOTH t=0 (weight 2) and t=300 (weight 2) to expire -> wait until t=1300 (800ms)!
    dec_4 = sw.consume("k", cost=4)
    assert dec_4.allowed is False
    assert dec_4.retry_after_ms == 800

    # At t=999, t=0 entry has NOT expired yet
    clock.set_ms(999)
    assert sw.used("k") == 4
    # At t=1000, t=0 entry HAS expired -> used=2 -> cost=3 succeeds
    clock.set_ms(1000)
    assert sw.used("k") == 2
    assert sw.consume("k", cost=3).allowed is True
    assert sw.used("k") == 5


def test_hierarchical_rollback_across_both_token_bucket_and_sliding_window():
    clock = ManualClock(0)
    limiter = HierarchicalQuotaLimiter(
        [
            TierSpec(
                "org",
                token_bucket=TokenBucketConfig(capacity=10, refill_per_sec=1.0),
                sliding_window=SlidingWindowConfig(limit=10, window_ms=5000),
            ),
            TierSpec(
                "team",
                token_bucket=TokenBucketConfig(capacity=8, refill_per_sec=1.0),
                sliding_window=SlidingWindowConfig(limit=8, window_ms=5000),
            ),
            TierSpec(
                "user",
                sliding_window=SlidingWindowConfig(limit=3, window_ms=5000),
            ),
        ],
        clock=clock,
    )

    # First weighted request cost=2 succeeds across all 3 tiers
    assert limiter.allow(("o1", "t1", "u1"), cost=2).allowed is True
    # Second weighted request cost=2 fails at user tier (2+2 > 3) -> MUST rollback org & team!
    rej = limiter.allow(("o1", "t1", "u1"), cost=2)
    assert rej.allowed is False
    assert rej.rejected_tier == "user"

    # Org must still have 8 remaining, team must still have 6 remaining!
    rem_other = limiter.remaining_for(("o1", "t1", "u2"))
    assert rem_other["org"] == 8.0
    assert rem_other["team"] == 6.0

    # u2 can now consume cost=3 twice (total 6) without hitting team cap (2+6=8)
    assert limiter.allow(("o1", "t1", "u2"), cost=3).allowed is True
    assert limiter.allow(("o1", "t1", "u3"), cost=3).allowed is True
    # Now team is at 8/8; u4 fails at team -> MUST rollback org!
    rej_team = limiter.allow(("o1", "t1", "u4"), cost=1)
    assert rej_team.allowed is False
    assert rej_team.rejected_tier == "team"
    assert limiter.remaining_for(("o1", "t2", "u5"))["org"] == 2.0
