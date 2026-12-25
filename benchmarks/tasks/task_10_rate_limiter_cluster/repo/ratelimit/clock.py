"""Deterministic clock abstractions for rate limiting."""

from __future__ import annotations

from typing import Protocol


class Clock(Protocol):
    """Protocol providing monotonic timestamps in seconds."""

    def now(self) -> float:
        """Return the current timestamp in seconds."""


class ManualClock:
    """Controllable clock for deterministic simulations and tests."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = float(start)

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        """Advance the clock forward by a non-negative number of seconds."""
        if seconds < 0:
            raise ValueError(f"Cannot advance clock backwards by {seconds}")
        self._now += float(seconds)
        return self._now

    def set(self, timestamp: float) -> float:
        """Set the clock to an explicit timestamp."""
        self._now = float(timestamp)
        return self._now
