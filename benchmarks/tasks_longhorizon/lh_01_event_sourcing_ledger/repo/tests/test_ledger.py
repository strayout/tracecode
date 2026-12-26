"""Visible tests for the event-sourced ledger."""

from ledger import AccountType, LedgerService


def test_snapshot_replay_does_not_double_apply_boundary():
    svc = LedgerService(snapshot_interval=3)
    svc.open_account("acct-1", "Alice", initial_cents=10_000, timestamp="2026-03-01T10:00:00Z")
    svc.deposit("acct-1", 5_000, timestamp="2026-03-01T10:01:00Z", memo="payroll")
    # Sequence 3 triggers automatic snapshot (balance should be 13,000)
    svc.withdraw("acct-1", 2_000, timestamp="2026-03-01T10:02:00Z", memo="rent")
    svc.deposit("acct-1", 1_500, timestamp="2026-03-01T10:03:00Z", memo="rebate")

    snap_state = svc.get_account("acct-1", use_snapshot=True)
    full_state = svc.get_account("acct-1", use_snapshot=False)
    assert snap_state is not None and full_state is not None
    assert full_state.balance_cents == 14_500
    assert snap_state.balance_cents == 14_500
    assert snap_state.event_count == 4


def test_transfer_with_idempotency_key_credits_both_legs_and_is_retry_safe():
    svc = LedgerService(snapshot_interval=10)
    svc.open_account("checking", "Bob", initial_cents=10_000)
    svc.open_account("savings", "Bob", initial_cents=2_000)

    d1, c1 = svc.transfer("checking", "savings", 8_000, idempotency_key="tx-save-001", memo="monthly")
    assert d1.stream_id == "checking"
    assert c1.stream_id == "savings"
    assert d1.event_id != c1.event_id

    # Retrying the same transfer must return original events even though checking now has only 2,000 cents
    d2, c2 = svc.transfer("checking", "savings", 8_000, idempotency_key="tx-save-001", memo="monthly")
    assert d2.event_id == d1.event_id
    assert c2.event_id == c1.event_id

    assert svc.get_account("checking").balance_cents == 2_000
    assert svc.get_account("savings").balance_cents == 10_000
    tb = svc.reconcile("USD")
    assert tb.balanced is True
    assert tb.total_balance_cents == 12_000


def test_verbose_audit_dump_and_multi_account_reconciliation():
    svc = LedgerService(snapshot_interval=5)
    for idx in range(1, 5):
        svc.open_account(f"op-{idx}", f"Desk-{idx}", account_type=AccountType.ASSET, initial_cents=50_000)

    for step in range(45):
        src = f"op-{(step % 4) + 1}"
        dst = f"op-{((step + 1) % 4) + 1}"
        svc.transfer(
            src,
            dst,
            100 + (step % 7) * 50,
            timestamp=f"2026-03-02T12:{step // 60:02d}:{step % 60:02d}Z",
            idempotency_key=f"batch-xfer-{step:04d}",
            memo=f"settlement-batch-{step:04d}",
        )

    dump = svc.audit_report("USD")
    print(dump)
    tb = svc.reconcile("USD")
    assert tb.balanced is True
    assert tb.total_balance_cents == 200_000
