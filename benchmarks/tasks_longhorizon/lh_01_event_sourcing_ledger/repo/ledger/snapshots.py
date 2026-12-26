"""Snapshot storage and integrity verification for ledger aggregates."""

from __future__ import annotations

import hashlib
import json

from ledger.models import AccountState, Snapshot


def compute_state_checksum(state: AccountState) -> str:
    payload = {
        "account_id": state.account_id,
        "owner": state.owner,
        "account_type": state.account_type.value,
        "currency": state.currency,
        "balance_cents": state.balance_cents,
        "last_sequence": state.last_sequence,
        "is_closed": state.is_closed,
        "allow_overdraft": state.allow_overdraft,
        "event_count": state.event_count,
        "total_debits_cents": state.total_debits_cents,
        "total_credits_cents": state.total_credits_cents,
    }
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


class SnapshotStore:
    """Stores historical checkpoints per account stream."""

    def __init__(self, max_per_account: int = 5) -> None:
        self._max_per_account = max(1, max_per_account)
        self._history: dict[str, list[Snapshot]] = {}

    def save(self, state: AccountState, created_at: str = "2026-01-01T00:00:00Z") -> Snapshot:
        cloned = state.clone()
        snap = Snapshot(
            account_id=cloned.account_id,
            last_sequence=cloned.last_sequence,
            state=cloned,
            created_at=created_at,
            checksum=compute_state_checksum(cloned),
        )
        bucket = self._history.setdefault(cloned.account_id, [])
        bucket.append(snap)
        bucket.sort(key=lambda s: s.last_sequence)
        if len(bucket) > self._max_per_account:
            del bucket[: len(bucket) - self._max_per_account]
        return snap

    def latest(self, account_id: str) -> Snapshot | None:
        bucket = self._history.get(account_id)
        if not bucket:
            return None
        snap = bucket[-1]
        if compute_state_checksum(snap.state) != snap.checksum:
            raise ValueError(f"Corrupted snapshot checksum for account {account_id}")
        return Snapshot(
            account_id=snap.account_id,
            last_sequence=snap.last_sequence,
            state=snap.state.clone(),
            created_at=snap.created_at,
            checksum=snap.checksum,
        )

    def at_or_before(self, account_id: str, sequence: int) -> Snapshot | None:
        bucket = self._history.get(account_id, [])
        candidates = [s for s in bucket if s.last_sequence <= sequence]
        if not candidates:
            return None
        chosen = candidates[-1]
        return Snapshot(
            account_id=chosen.account_id,
            last_sequence=chosen.last_sequence,
            state=chosen.state.clone(),
            created_at=chosen.created_at,
            checksum=chosen.checksum,
        )

    def list_snapshots(self, account_id: str) -> list[Snapshot]:
        return list(self._history.get(account_id, []))

    def clear(self, account_id: str | None = None) -> None:
        if account_id is None:
            self._history.clear()
        else:
            self._history.pop(account_id, None)
