"""Append-only event store with stream sequencing and idempotency indexing."""

from __future__ import annotations

import itertools
from typing import Any

from ledger.models import EventType, LedgerEvent


class ConcurrencyError(RuntimeError):
    """Raised when optimistic expected_sequence does not match current stream head."""


class EventStore:
    """In-memory append-only event log partitioned by stream_id."""

    def __init__(self) -> None:
        self._streams: dict[str, list[LedgerEvent]] = {}
        self._global_log: list[LedgerEvent] = []
        self._idempotency_index: dict[str, LedgerEvent] = {}
        self._id_counter = itertools.count(1)

    def stream_ids(self) -> list[str]:
        return sorted(self._streams.keys())

    def current_sequence(self, stream_id: str) -> int:
        events = self._streams.get(stream_id)
        if not events:
            return 0
        return events[-1].sequence

    def lookup_idempotency(self, key: str) -> LedgerEvent | None:
        return self._idempotency_index.get(key)

    def append(
        self,
        stream_id: str,
        event_type: EventType,
        *,
        amount_cents: int = 0,
        currency: str = "USD",
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
        counterparty_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        expected_sequence: int | None = None,
    ) -> tuple[LedgerEvent, bool]:
        """Append an event or return an already-recorded event for the same idempotency_key.

        Returns `(event, is_duplicate)`.
        """
        if idempotency_key is not None and idempotency_key in self._idempotency_index:
            return self._idempotency_index[idempotency_key], True

        stream = self._streams.setdefault(stream_id, [])
        cur_seq = stream[-1].sequence if stream else 0
        if expected_sequence is not None and cur_seq != expected_sequence:
            raise ConcurrencyError(
                f"Stream {stream_id} expected sequence {expected_sequence}, actual {cur_seq}"
            )

        next_seq = cur_seq + 1
        event = LedgerEvent(
            event_id=f"evt-{next(self._id_counter):07d}",
            stream_id=stream_id,
            sequence=next_seq,
            event_type=event_type,
            amount_cents=amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
            counterparty_id=counterparty_id,
            metadata=dict(metadata or {}),
        )
        stream.append(event)
        self._global_log.append(event)
        if idempotency_key is not None:
            self._idempotency_index[idempotency_key] = event
        return event, False

    def load_stream(self, stream_id: str) -> list[LedgerEvent]:
        return list(self._streams.get(stream_id, []))

    def events_after(self, stream_id: str, after_sequence: int) -> list[LedgerEvent]:
        """Return events for a stream following `after_sequence`."""
        stream = self._streams.get(stream_id, [])
        tail = [ev for ev in stream if ev.sequence >= after_sequence]
        tail.sort(key=lambda ev: (ev.timestamp, ev.sequence))
        return tail

    def all_events(self) -> list[LedgerEvent]:
        return list(self._global_log)

    def events_by_correlation(self, correlation_id: str) -> list[LedgerEvent]:
        return [ev for ev in self._global_log if ev.correlation_id == correlation_id]

    def total_event_count(self) -> int:
        return len(self._global_log)
