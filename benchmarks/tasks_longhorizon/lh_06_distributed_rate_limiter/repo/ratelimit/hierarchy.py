"""Multi-tier hierarchical tenant quota limiter (e.g. org -> team -> user)."""

from __future__ import annotations

from dataclasses import dataclass

from ratelimit.clock import Clock, ManualClock
from ratelimit.models import RateLimitDecision, SlidingWindowConfig, TelemetryRecord, TokenBucketConfig
from ratelimit.sliding_window import SlidingWindowLimiter
from ratelimit.telemetry import TelemetryCollector
from ratelimit.token_bucket import TokenBucketLimiter


@dataclass(frozen=True)
class TierSpec:
    """Configuration for a single level in a quota hierarchy."""

    name: str
    token_bucket: TokenBucketConfig | None = None
    sliding_window: SlidingWindowConfig | None = None

    def __post_init__(self) -> None:
        if self.token_bucket is None and self.sliding_window is None:
            raise ValueError(f"Tier {self.name!r} must configure at least one limiter")


class _TierRuntime:
    def __init__(self, spec: TierSpec, clock: Clock) -> None:
        self.spec = spec
        self.tb = TokenBucketLimiter(spec.token_bucket, clock=clock) if spec.token_bucket else None
        self.sw = SlidingWindowLimiter(spec.sliding_window, clock=clock) if spec.sliding_window else None

    def consume(self, key: str, cost: int) -> RateLimitDecision:
        tb_dec: RateLimitDecision | None = None
        if self.tb is not None:
            tb_dec = self.tb.consume(key, cost=cost)
            if not tb_dec.allowed:
                return tb_dec

        if self.sw is not None:
            sw_dec = self.sw.consume(key, cost=cost)
            if not sw_dec.allowed:
                if self.tb is not None:
                    self.tb.refund(key, cost=cost)
                return sw_dec
            if tb_dec is not None:
                return RateLimitDecision(
                    allowed=True,
                    remaining=min(tb_dec.remaining, sw_dec.remaining),
                    limit=min(tb_dec.limit, sw_dec.limit),
                    retry_after_ms=0,
                )
            return sw_dec

        assert tb_dec is not None
        return tb_dec

    def refund(self, key: str, cost: int) -> None:
        if self.tb is not None:
            self.tb.refund(key, cost=cost)
        if self.sw is not None:
            self.sw.refund(key, cost=cost)

    def remaining(self, key: str) -> float:
        vals: list[float] = []
        if self.tb is not None:
            vals.append(self.tb.available(key))
        if self.sw is not None:
            vals.append(float(self.sw.remaining(key)))
        return min(vals) if vals else 0.0


class HierarchicalQuotaLimiter:
    """Enforces ordered parent-to-child rate limits with optional telemetry."""

    def __init__(
        self,
        tiers: list[TierSpec],
        *,
        clock: Clock | None = None,
        telemetry: TelemetryCollector | None = None,
    ) -> None:
        if not tiers:
            raise ValueError("HierarchicalQuotaLimiter requires at least one tier")
        self.clock: Clock = clock if clock is not None else ManualClock()
        self.telemetry = telemetry
        self._tiers: list[_TierRuntime] = [_TierRuntime(t, self.clock) for t in tiers]
        self._tier_map: dict[str, _TierRuntime] = {t.spec.name: t for t in self._tiers}

    @property
    def tier_names(self) -> tuple[str, ...]:
        return tuple(t.spec.name for t in self._tiers)

    def allow(self, tier_keys: tuple[str, ...] | list[str], *, cost: int = 1) -> RateLimitDecision:
        if len(tier_keys) != len(self._tiers):
            raise ValueError(
                f"Expected {len(self._tiers)} tier keys ({self.tier_names}), got {len(tier_keys)}"
            )
        if cost <= 0:
            raise ValueError("cost must be positive")

        scoped_keys: list[str] = []
        prefix = ""
        for tier, raw_k in zip(self._tiers, tier_keys):
            prefix = f"{prefix}/{tier.spec.name}:{raw_k}" if prefix else f"{tier.spec.name}:{raw_k}"
            scoped_keys.append(prefix)

        tier_rem: dict[str, float] = {}
        min_rem = float("inf")
        min_lim = 10**9

        for tier, skey in zip(self._tiers, scoped_keys):
            dec = tier.consume(skey, cost=cost)
            if not dec.allowed:
                rem_snap = {
                    t.spec.name: t.remaining(sk)
                    for t, sk in zip(self._tiers, scoped_keys)
                }
                rejected = RateLimitDecision(
                    allowed=False,
                    remaining=dec.remaining,
                    limit=dec.limit,
                    retry_after_ms=dec.retry_after_ms,
                    rejected_tier=tier.spec.name,
                    tier_remaining=rem_snap,
                )
                self._record(tuple(tier_keys), cost, rejected)
                return rejected
            tier_rem[tier.spec.name] = dec.remaining
            min_rem = min(min_rem, dec.remaining)
            min_lim = min(min_lim, dec.limit)

        accepted = RateLimitDecision(
            allowed=True,
            remaining=min_rem,
            limit=min_lim,
            retry_after_ms=0,
            rejected_tier=None,
            tier_remaining=tier_rem,
        )
        self._record(tuple(tier_keys), cost, accepted)
        return accepted

    def remaining_for(self, tier_keys: tuple[str, ...] | list[str]) -> dict[str, float]:
        if len(tier_keys) != len(self._tiers):
            raise ValueError(f"Expected {len(self._tiers)} tier keys, got {len(tier_keys)}")
        out: dict[str, float] = {}
        prefix = ""
        for tier, raw_k in zip(self._tiers, tier_keys):
            prefix = f"{prefix}/{tier.spec.name}:{raw_k}" if prefix else f"{tier.spec.name}:{raw_k}"
            out[tier.spec.name] = tier.remaining(prefix)
        return out

    def describe_tiers(self) -> list[dict[str, object]]:
        """Return structured metadata describing configured limits for every tier."""
        info: list[dict[str, object]] = []
        for tier in self._tiers:
            entry: dict[str, object] = {"name": tier.spec.name}
            if tier.spec.token_bucket is not None:
                entry["token_bucket"] = {
                    "capacity": tier.spec.token_bucket.capacity,
                    "refill_per_sec": tier.spec.token_bucket.refill_per_sec,
                }
            if tier.spec.sliding_window is not None:
                entry["sliding_window"] = {
                    "limit": tier.spec.sliding_window.limit,
                    "window_ms": tier.spec.sliding_window.window_ms,
                }
            info.append(entry)
        return info

    def reset_all(self) -> None:
        """Clear all state across every tier's token buckets and sliding windows."""
        for tier in self._tiers:
            if tier.tb is not None:
                tier.tb.reset()
            if tier.sw is not None:
                tier.sw.reset()

    def _record(self, path: tuple[str, ...], cost: int, dec: RateLimitDecision) -> None:
        if self.telemetry is None:
            return
        self.telemetry.record(
            TelemetryRecord(
                timestamp_ms=self.clock.now_ms(),
                path=path,
                cost=cost,
                allowed=dec.allowed,
                rejected_tier=dec.rejected_tier,
                retry_after_ms=dec.retry_after_ms,
                remaining_snapshot=dict(dec.tier_remaining),
            )
        )
