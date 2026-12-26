"""High-level CQRS service facade coordinating store, snapshots, projections, and audit."""

from __future__ import annotations

from ledger.audit import AuditReportFormatter
from ledger.commands import CommandHandler
from ledger.models import AccountState, AccountType, LedgerEvent, Snapshot, TrialBalance
from ledger.projection import LedgerProjection
from ledger.snapshots import SnapshotStore
from ledger.store import EventStore


class LedgerService:
    """Facade exposing write commands, snapshot checkpoints, and read queries."""

    def __init__(self, *, snapshot_interval: int = 10) -> None:
        self.store = EventStore()
        self.snapshots = SnapshotStore()
        self.projection = LedgerProjection(self.store, self.snapshots)
        self.commands = CommandHandler(self.store, self.projection)
        self.auditor = AuditReportFormatter(self.store, self.projection)
        self._snapshot_interval = max(1, snapshot_interval)

    def _maybe_snapshot(self, account_id: str, timestamp: str) -> Snapshot | None:
        seq = self.store.current_sequence(account_id)
        if seq > 0 and seq % self._snapshot_interval == 0:
            state = self.projection.rebuild_account(account_id, use_snapshot=False)
            if state is not None:
                return self.snapshots.save(state, created_at=timestamp)
        return None

    def create_snapshot(self, account_id: str, timestamp: str = "2026-01-01T00:00:00Z") -> Snapshot:
        state = self.projection.rebuild_account(account_id, use_snapshot=True)
        if state is None:
            raise ValueError(f"Cannot snapshot missing account: {account_id}")
        return self.snapshots.save(state, created_at=timestamp)

    def open_account(
        self,
        account_id: str,
        owner: str,
        *,
        account_type: AccountType = AccountType.ASSET,
        currency: str = "USD",
        initial_cents: int = 0,
        allow_overdraft: bool = False,
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
    ) -> LedgerEvent:
        ev = self.commands.open_account(
            account_id,
            owner,
            account_type=account_type,
            currency=currency,
            initial_cents=initial_cents,
            allow_overdraft=allow_overdraft,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
        )
        self._maybe_snapshot(account_id, timestamp)
        return ev

    def deposit(
        self,
        account_id: str,
        amount_cents: int,
        *,
        currency: str = "USD",
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
        memo: str = "",
    ) -> LedgerEvent:
        ev = self.commands.deposit(
            account_id,
            amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            memo=memo,
        )
        self._maybe_snapshot(account_id, timestamp)
        return ev

    def withdraw(
        self,
        account_id: str,
        amount_cents: int,
        *,
        currency: str = "USD",
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
        memo: str = "",
    ) -> LedgerEvent:
        ev = self.commands.withdraw(
            account_id,
            amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            memo=memo,
        )
        self._maybe_snapshot(account_id, timestamp)
        return ev

    def transfer(
        self,
        source_id: str,
        target_id: str,
        amount_cents: int,
        *,
        currency: str = "USD",
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
        memo: str = "",
    ) -> tuple[LedgerEvent, LedgerEvent]:
        debit_ev, credit_ev = self.commands.transfer(
            source_id,
            target_id,
            amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
            memo=memo,
        )
        self._maybe_snapshot(source_id, timestamp)
        self._maybe_snapshot(target_id, timestamp)
        return debit_ev, credit_ev

    def get_account(self, account_id: str, *, use_snapshot: bool = True) -> AccountState | None:
        return self.projection.rebuild_account(account_id, use_snapshot=use_snapshot)

    def reconcile(self, currency: str = "USD") -> TrialBalance:
        return self.projection.trial_balance(currency=currency, use_snapshot=True)

    def audit_report(self, currency: str = "USD") -> str:
        return self.auditor.format_full_audit_dump(currency=currency)
