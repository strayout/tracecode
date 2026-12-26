"""Visible tests for distributed rate limiter (emits realistic telemetry dumps)."""

from ratelimit import (
    HierarchicalQuotaLimiter,
    ManualClock,
    SlidingWindowConfig,
    SlidingWindowLimiter,
    TelemetryCollector,
    TierSpec,
    TokenBucketConfig,
    TokenBucketLimiter,
)


def test_token_bucket_subsecond_refill_without_truncation_drift():
    clock = ManualClock(0)
    tb = TokenBucketLimiter(TokenBucketConfig(capacity=5, refill_per_sec=5.0), clock=clock)

    # Drain all 5 burst tokens
    assert tb.consume("k1", cost=5).allowed is True
    assert tb.consume("k1", cost=1).allowed is False

    # Poll every 100ms for 1000ms (10 ticks x 0.5 tokens/tick = exactly 5.0 tokens)
    for _ in range(10):
        clock.advance_ms(100)
        _ = tb.available("k1")

    assert tb.available("k1") == 5.0
    assert tb.consume("k1", cost=5).allowed is True


def test_sliding_window_exact_boundary_and_weighted_cost():
    clock = ManualClock(0)
    sw = SlidingWindowLimiter(SlidingWindowConfig(limit=3, window_ms=1000), clock=clock)

    assert sw.consume("u1", cost=2).allowed is True
    assert sw.remaining("u1") == 1
    assert sw.consume("u1", cost=2).allowed is False
    assert sw.consume("u1", cost=1).allowed is True
    assert sw.remaining("u1") == 0

    # At exact boundary t=1000ms, entries from t=0ms must have expired
    clock.set_ms(1000)
    assert sw.remaining("u1") == 3
    assert sw.consume("u1", cost=3).allowed is True


def test_hierarchical_parent_quota_rolled_back_on_child_reject():
    clock = ManualClock(0)
    telemetry = TelemetryCollector()
    limiter = HierarchicalQuotaLimiter(
        [
            TierSpec("org", token_bucket=TokenBucketConfig(capacity=10, refill_per_sec=1.0)),
            TierSpec("team", sliding_window=SlidingWindowConfig(limit=6, window_ms=10_000)),
            TierSpec("user", token_bucket=TokenBucketConfig(capacity=2, refill_per_sec=1.0)),
        ],
        clock=clock,
        telemetry=telemetry,
    )

    # User u1 consumes 2 (hits user cap)
    assert limiter.allow(("acme", "core", "u1")).allowed is True
    assert limiter.allow(("acme", "core", "u1")).allowed is True

    # Emit realistic noisy burst of rejected requests from u1
    for _ in range(60):
        dec = limiter.allow(("acme", "core", "u1"))
        assert dec.allowed is False
        assert dec.rejected_tier == "user"

    print(telemetry.format_verbose_dump())

    # Ancestor org & team quotas must NOT have been drained by u1's rejected requests
    rem = limiter.remaining_for(("acme", "core", "u2"))
    assert rem["org"] == 8.0
    assert rem["team"] == 4.0
    assert rem["user"] == 2.0
