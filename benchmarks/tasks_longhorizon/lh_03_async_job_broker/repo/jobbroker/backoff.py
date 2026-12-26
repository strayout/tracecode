"""Exponential retry backoff calculator with deterministic jitter."""

from __future__ import annotations

import hashlib

from jobbroker.models import RetryPolicy


class BackoffPolicy:
    """Computes retry delays from a job's RetryPolicy."""

    def __init__(self, policy: RetryPolicy) -> None:
        self.policy = policy

    @staticmethod
    def _deterministic_unit_offset(seed_key: str) -> float:
        """Return a deterministic value in [-1.0, +1.0] derived from `seed_key`."""
        digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
        raw_int = int.from_bytes(digest[:4], "big")
        unit = raw_int / float(0xFFFFFFFF)
        return (unit * 2.0) - 1.0

    def compute_delay(self, retry_number: int, job_id: str = "") -> float:
        """Compute backoff delay in seconds for 1-indexed `retry_number`."""
        if retry_number <= 0:
            return 0.0
        exponent = retry_number
        raw = self.policy.base_delay_sec * (self.policy.multiplier ** exponent)
        capped = min(raw, self.policy.max_delay_sec)
        if self.policy.jitter_ratio > 0.0:
            offset = self._deterministic_unit_offset(f"{job_id}:{retry_number}")
            jitter = capped * self.policy.jitter_ratio * offset
            return max(0.0, round(capped + jitter, 6))
        return round(capped, 6)

    def schedule_preview(self, job_id: str = "") -> list[float]:
        """Return planned delays for every retry attempt from 1..max_retries."""
        return [
            self.compute_delay(r, job_id=job_id)
            for r in range(1, self.policy.max_retries + 1)
        ]
