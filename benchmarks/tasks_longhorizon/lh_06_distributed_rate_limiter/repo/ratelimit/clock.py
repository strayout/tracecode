"""Millisecond-precision clock interface and deterministic virtual clock."""

from __future__ import annotations

import time
from typing import Protocol


class Clock(Protocol):
    def now_ms(self) -> int: ...


class SystemClock:
    def now_ms(self) -> int:
        return int(time.monotonic() * 1000)


class ManualClock:
    """Controllable integer-millisecond clock for deterministic rate-limit tests."""

    def __init__(self, initial_ms: int = 0) -> None:
        self._now_ms = int(initial_ms)

    def now_ms(self) -> int:
        return self._now_ms

    def advance_ms(self, delta_ms: int) -> int:
        if delta_ms < 0:
            raise ValueError("ManualClock cannot move backwards")
        self._now_ms += int(delta_ms)
        return self._now_ms

    def set_ms(self, timestamp_ms: int) -> int:
        self._now_ms = int(timestamp_ms)
        return self._now_ms
