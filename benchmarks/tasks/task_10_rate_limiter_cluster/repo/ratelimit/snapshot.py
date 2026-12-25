"""Snapshot serialization and restoration for RateLimiterCluster state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Union

from ratelimit.buckets import SlidingWindowLimiter, TokenBucket
from ratelimit.clock import Clock
from ratelimit.models import BucketState, Rule, WindowState
from ratelimit.router import RateLimiterCluster

LimiterState = Union[BucketState, WindowState]


@dataclass(frozen=True)
class ClusterSnapshot:
    """Immutable point-in-time capture of all rules and limiter states."""

    timestamp: float
    rules: tuple[Rule, ...]
    states: dict[str, LimiterState]


def export_snapshot(cluster: RateLimiterCluster) -> ClusterSnapshot:
    """Capture rules and internal states of every limiter in the cluster."""
    rules: list[Rule] = []
    states: dict[str, LimiterState] = {}
    for key in cluster.keys():
        rules.append(cluster.rule(key))
        states[key] = cluster.limiter(key).state()
    return ClusterSnapshot(
        timestamp=cluster.clock.now(),
        rules=tuple(rules),
        states=states,
    )


def import_snapshot(snapshot: ClusterSnapshot, clock: Clock) -> RateLimiterCluster:
    """Reconstruct a RateLimiterCluster from a ClusterSnapshot."""
    cluster = RateLimiterCluster(clock=clock)
    for rule in snapshot.rules:
        cluster.add_rule(rule)
        limiter = cluster.limiter(rule.key)
        saved = snapshot.states[rule.key]
        if isinstance(limiter, TokenBucket) and isinstance(saved, BucketState):
            limiter.restore(saved)
        elif isinstance(limiter, SlidingWindowLimiter) and isinstance(saved, WindowState):
            limiter.restore(saved)
        else:
            raise TypeError(f"Mismatched snapshot state for key {rule.key!r}")
    return cluster
