"""Read-side state projections and trial-balance computations."""

from __future__ import annotations

from ledger.models import AccountState, AccountType, EventType, LedgerEvent, TrialBalance
from ledger.snapshots import SnapshotStore
from ledger.store import EventStore


class LedgerProjection:
    """Reconstructs account states and aggregate balances from events and snapshots."""

    def __init__(self, store: EventStore, snapshots: SnapshotStore) -> None:
        self._store = store
        self._snapshots = snapshots

    @staticmethod
    def apply_event(state: AccountState | None, event: LedgerEvent) -> AccountState:
        if event.event_type == EventType.ACCOUNT_OPENED:
            owner = str(event.metadata.get("owner", "unknown"))
            raw_type = str(event.metadata.get("account_type", AccountType.ASSET.value))
            allow_overdraft = bool(event.metadata.get("allow_overdraft", False))
            acct = AccountState(
                account_id=event.stream_id,
                owner=owner,
                account_type=AccountType(raw_type),
                currency=event.currency,
                balance_cents=event.amount_cents,
                last_sequence=event.sequence,
                is_closed=False,
                allow_overdraft=allow_overdraft,
                event_count=1,
                total_credits_cents=event.amount_cents if event.amount_cents > 0 else 0,
                total_debits_cents=0,
            )
            return acct

        if state is None:
            raise ValueError(
                f"Cannot apply {event.event_type.value} to uninitialized stream {event.stream_id}"
            )

        next_state = state.clone()
        delta = event.signed_delta()
        next_state.balance_cents += delta
        next_state.last_sequence = event.sequence
        next_state.event_count += 1
        if delta > 0:
            next_state.total_credits_cents += delta
        elif delta < 0:
            next_state.total_debits_cents += abs(delta)

        if event.event_type == EventType.ACCOUNT_CLOSED:
            next_state.is_closed = True
        return next_state

    def rebuild_account(self, account_id: str, *, use_snapshot: bool = True) -> AccountState | None:
        """Rebuild an account's current state from the latest snapshot plus tail events."""
        state: AccountState | None = None
        after_seq = 0

        if use_snapshot:
            snap = self._snapshots.latest(account_id)
            if snap is not None:
                state = snap.state.clone()
                after_seq = snap.last_sequence

        if state is None:
            events = self._store.load_stream(account_id)
        else:
            events = self._store.events_after(account_id, after_seq)

        ordered = sorted(events, key=lambda ev: ev.timestamp)
        for ev in ordered:
            state = self.apply_event(state, ev)
        return state

    def rebuild_as_of(self, account_id: str, target_sequence: int) -> AccountState | None:
        """Rebuild an account strictly up to `target_sequence`."""
        snap = self._snapshots.at_or_before(account_id, target_sequence)
        state: AccountState | None = snap.state.clone() if snap is not None else None
        start_seq = snap.last_sequence if snap is not None else 0

        events = [
            ev
            for ev in self._store.load_stream(account_id)
            if start_seq < ev.sequence <= target_sequence
        ]
        events.sort(key=lambda ev: ev.sequence)
        for ev in events:
            state = self.apply_event(state, ev)
        return state

    def all_accounts(self, *, use_snapshot: bool = True) -> dict[str, AccountState]:
        result: dict[str, AccountState] = {}
        for sid in self._store.stream_ids():
            st = self.rebuild_account(sid, use_snapshot=use_snapshot)
            if st is not None:
                result[sid] = st
        return result

    def trial_balance(self, currency: str = "USD", *, use_snapshot: bool = True) -> TrialBalance:
        accounts = self.all_accounts(use_snapshot=use_snapshot)
        balances: dict[str, int] = {}
        for acct_id, st in sorted(accounts.items()):
            if st.currency == currency:
                balances[acct_id] = st.balance_cents

        transfer_debits = 0
        transfer_credits = 0
        external_inflow = 0
        for ev in self._store.all_events():
            if ev.currency != currency:
                continue
            if ev.event_type == EventType.ACCOUNT_OPENED:
                external_inflow += ev.amount_cents
            elif ev.event_type == EventType.DEPOSITED:
                external_inflow += ev.amount_cents
            elif ev.event_type in (EventType.WITHDRAWN, EventType.FEE_ASSESSED):
                external_inflow -= ev.amount_cents
            elif ev.event_type == EventType.TRANSFER_DEBIT:
                transfer_debits += ev.amount_cents
            elif ev.event_type == EventType.TRANSFER_CREDIT:
                transfer_credits += ev.amount_cents

        total_bal = sum(balances.values())
        balanced = (transfer_debits == transfer_credits) and (total_bal == external_inflow)
        return TrialBalance(
            currency=currency,
            account_balances=balances,
            total_balance_cents=total_bal,
            transfer_debit_total_cents=transfer_debits,
            transfer_credit_total_cents=transfer_credits,
            external_net_inflow_cents=external_inflow,
            balanced=balanced,
        )
