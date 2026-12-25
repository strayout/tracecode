"""Clock abstractions for deterministic TTL testing."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    """Monotonic-compatible time source returning seconds as float."""

    def now(self) -> float: ...


class SystemClock:
    """Production clock backed by time.monotonic."""

    def now(self) -> float:
        return time.monotonic()


class FakeClock:
    """Deterministic controllable clock for unit and simulation tests."""

    def __init__(self, initial: float = 0.0) -> None:
        self._now = float(initial)

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("Cannot advance FakeClock backwards")
        self._now += float(seconds)
        return self._now

    def set(self, timestamp: float) -> float:
        self._now = float(timestamp)
        return self._now
