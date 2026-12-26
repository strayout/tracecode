"""Deterministic and wall-clock time sources for scheduling and lease expiry."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float: ...


class SystemClock:
    """Monotonic wall-clock backed time source."""

    def now(self) -> float:
        return time.monotonic()


class ManualClock:
    """Controllable virtual clock for reproducible scheduling and timeout tests."""

    def __init__(self, initial: float = 1_000.0) -> None:
        self._now = float(initial)

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError("Cannot move ManualClock backwards")
        self._now += float(seconds)
        return self._now

    def set(self, timestamp: float) -> float:
        self._now = float(timestamp)
        return self._now
