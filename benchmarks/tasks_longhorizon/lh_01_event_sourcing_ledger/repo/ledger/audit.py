"""Verbose audit trail and reconciliation report formatters."""

from __future__ import annotations

from ledger.models import AuditLine, EventType, Money, TrialBalance
from ledger.projection import LedgerProjection
from ledger.store import EventStore


class AuditReportFormatter:
    """Produces detailed textual statements and trial balance reports."""

    def __init__(self, store: EventStore, projection: LedgerProjection) -> None:
        self._store = store
        self._projection = projection

    def build_account_lines(self, account_id: str) -> list[AuditLine]:
        events = sorted(self._store.load_stream(account_id), key=lambda ev: ev.sequence)
        lines: list[AuditLine] = []
        running = 0
        for ev in events:
            if ev.event_type == EventType.ACCOUNT_OPENED:
                delta = ev.amount_cents
            else:
                delta = ev.signed_delta()
            running += delta
            lines.append(
                AuditLine(
                    sequence=ev.sequence,
                    timestamp=ev.timestamp,
                    event_type=ev.event_type.value,
                    delta_cents=delta,
                    running_balance_cents=running,
                    counterparty_id=ev.counterparty_id,
                    correlation_id=ev.correlation_id,
                    memo=str(ev.metadata.get("memo", "")),
                )
            )
        return lines

    def format_account_statement(self, account_id: str) -> str:
        state = self._projection.rebuild_account(account_id)
        if state is None:
            return f"[ACCOUNT {account_id}: NOT FOUND]"

        audit_lines = self.build_account_lines(account_id)
        out: list[str] = [
            f"=== ACCOUNT STATEMENT: {account_id} ({state.owner}) ===",
            f"Type: {state.account_type.value} | Currency: {state.currency} | Status: {'CLOSED' if state.is_closed else 'OPEN'}",
            f"Current Balance: {Money(state.balance_cents, state.currency).formatted()} | Seq: {state.last_sequence} | Events: {state.event_count}",
            "-" * 96,
            f"{'SEQ':>4} | {'TIMESTAMP':<20} | {'TYPE':<16} | {'DELTA':>14} | {'RUNNING':>14} | COUNTERPARTY / MEMO",
            "-" * 96,
        ]
        for ln in audit_lines:
            delta_s = Money(ln.delta_cents, state.currency).formatted()
            run_s = Money(ln.running_balance_cents, state.currency).formatted()
            note = ln.counterparty_id or "-"
            if ln.memo:
                note = f"{note} ({ln.memo})"
            out.append(
                f"{ln.sequence:>4} | {ln.timestamp:<20} | {ln.event_type:<16} | {delta_s:>14} | {run_s:>14} | {note}"
            )
        out.append("-" * 96)
        return "\n".join(out)

    def format_trial_balance(self, tb: TrialBalance) -> str:
        lines: list[str] = [
            f"=== TRIAL BALANCE REPORT ({tb.currency}) ===",
            f"Balanced: {'YES' if tb.balanced else 'NO'}",
            f"Total Account Balances : {Money(tb.total_balance_cents, tb.currency).formatted()}",
            f"External Net Inflow    : {Money(tb.external_net_inflow_cents, tb.currency).formatted()}",
            f"Transfer Debits Total  : {Money(tb.transfer_debit_total_cents, tb.currency).formatted()}",
            f"Transfer Credits Total : {Money(tb.transfer_credit_total_cents, tb.currency).formatted()}",
            "-" * 64,
        ]
        for acct_id, bal in sorted(tb.account_balances.items()):
            lines.append(f"  {acct_id:<24} {Money(bal, tb.currency).formatted():>18}")
        lines.append("-" * 64)
        return "\n".join(lines)

    def format_full_audit_dump(self, currency: str = "USD") -> str:
        sections: list[str] = []
        tb = self._projection.trial_balance(currency=currency)
        sections.append(self.format_trial_balance(tb))
        for sid in self._store.stream_ids():
            sections.append(self.format_account_statement(sid))
        return "\n\n".join(sections)
