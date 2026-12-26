"""Hidden regression and edge-case tests for event-sourced ledger."""

import pytest

from ledger import (
    AccountClosedError,
    AccountType,
    InsufficientFundsError,
    LedgerService,
)


def test_snapshot_replay_respects_sequence_over_out_of_order_timestamps():
    svc = LedgerService(snapshot_interval=2)
    # Sequence 1 (later timestamp) and sequence 2 (earlier timestamp)
    svc.open_account("a1", "Ops", initial_cents=1_000, timestamp="2026-04-01T10:05:00Z")
    svc.deposit("a1", 500, timestamp="2026-04-01T10:04:00Z")  # seq 2 -> snapshot at 1500
    # Post-snapshot events with inverted clock timestamps: seq 3 withdraws, seq 4 closes
    svc.withdraw("a1", 1_500, timestamp="2026-04-01T10:03:00Z")  # seq 3 -> bal 0
    svc.commands.close_account("a1", timestamp="2026-04-01T10:02:00Z")  # seq 4 -> closed

    # Rebuild using snapshot AND without snapshot must agree identically
    with_snap = svc.get_account("a1", use_snapshot=True)
    no_snap = svc.get_account("a1", use_snapshot=False)
    assert with_snap is not None and no_snap is not None
    assert with_snap.balance_cents == 0
    assert no_snap.balance_cents == 0
    assert with_snap.last_sequence == 4
    assert no_snap.last_sequence == 4
    assert with_snap.is_closed is True
    assert no_snap.is_closed is True
    assert with_snap.event_count == 4


def test_events_after_strictly_greater_and_sequence_sorted():
    svc = LedgerService(snapshot_interval=100)
    svc.open_account("s1", "Owner", initial_cents=100, timestamp="2026-04-01T12:00:00Z")
    svc.deposit("s1", 200, timestamp="2026-04-01T11:00:00Z")
    svc.deposit("s1", 300, timestamp="2026-04-01T10:00:00Z")
    svc.withdraw("s1", 50, timestamp="2026-04-01T09:00:00Z")

    tail = svc.store.events_after("s1", 2)
    assert [e.sequence for e in tail] == [3, 4]
    assert svc.store.events_after("s1", 4) == []
    assert [e.sequence for e in svc.store.events_after("s1", 0)] == [1, 2, 3, 4]


def test_deposit_and_withdraw_idempotency_before_balance_or_close_checks():
    svc = LedgerService(snapshot_interval=2)
    svc.open_account("w1", "Carol", initial_cents=5_000)

    d1 = svc.deposit("w1", 2_000, idempotency_key="dep-1")
    d2 = svc.deposit("w1", 2_000, idempotency_key="dep-1")
    assert d1.event_id == d2.event_id
    assert svc.get_account("w1").balance_cents == 7_000

    # Withdraw 6,000 leaving 1,000; retrying with same key must NOT raise InsufficientFundsError
    w1 = svc.withdraw("w1", 6_000, idempotency_key="wd-1")
    w2 = svc.withdraw("w1", 6_000, idempotency_key="wd-1")
    assert w1.event_id == w2.event_id
    assert svc.get_account("w1").balance_cents == 1_000

    # New key exceeding remaining balance MUST still raise InsufficientFundsError
    with pytest.raises(InsufficientFundsError):
        svc.withdraw("w1", 6_000, idempotency_key="wd-2")

    # Withdraw remaining 1,000 and close account; retrying earlier keys must still return original events
    svc.withdraw("w1", 1_000, idempotency_key="wd-final")
    svc.commands.close_account("w1", idempotency_key="close-1")
    assert svc.deposit("w1", 2_000, idempotency_key="dep-1").event_id == d1.event_id
    assert svc.withdraw("w1", 6_000, idempotency_key="wd-1").event_id == w1.event_id
    with pytest.raises(AccountClosedError):
        svc.deposit("w1", 100, idempotency_key="dep-after-close")


def test_transfer_idempotency_across_multiple_snapshots_and_retries():
    svc = LedgerService(snapshot_interval=2)
    svc.open_account("treasury", "Corp", account_type=AccountType.EQUITY, initial_cents=100_000)
    svc.open_account("merchant", "Shop", account_type=AccountType.ASSET, initial_cents=0)

    pairs = []
    for i in range(10):
        pair = svc.transfer("treasury", "merchant", 10_000, idempotency_key=f"payout-{i}")
        pairs.append(pair)

    # Treasury is now at 0; retry every single transfer including first and last
    for i, (orig_d, orig_c) in enumerate(pairs):
        retry_d, retry_c = svc.transfer("treasury", "merchant", 10_000, idempotency_key=f"payout-{i}")
        assert retry_d.event_id == orig_d.event_id
        assert retry_c.event_id == orig_c.event_id

    t_state = svc.get_account("treasury", use_snapshot=True)
    m_state = svc.get_account("merchant", use_snapshot=True)
    assert t_state.balance_cents == 0
    assert m_state.balance_cents == 100_000
    assert t_state.balance_cents == svc.get_account("treasury", use_snapshot=False).balance_cents
    assert m_state.balance_cents == svc.get_account("merchant", use_snapshot=False).balance_cents

    tb = svc.reconcile("USD")
    assert tb.balanced is True
    assert tb.transfer_debit_total_cents == 100_000
    assert tb.transfer_credit_total_cents == 100_000
    assert tb.total_balance_cents == 100_000


def test_rebuild_as_of_with_snapshots():
    svc = LedgerService(snapshot_interval=2)
    svc.open_account("hist", "Dave", initial_cents=1_000)
    svc.deposit("hist", 500)   # seq 2 -> 1500 (snapshot)
    svc.withdraw("hist", 300)  # seq 3 -> 1200
    svc.deposit("hist", 800)   # seq 4 -> 2000 (snapshot)
    svc.withdraw("hist", 100)  # seq 5 -> 1900

    assert svc.projection.rebuild_as_of("hist", 1).balance_cents == 1_000
    assert svc.projection.rebuild_as_of("hist", 2).balance_cents == 1_500
    assert svc.projection.rebuild_as_of("hist", 3).balance_cents == 1_200
    assert svc.projection.rebuild_as_of("hist", 4).balance_cents == 2_000
    assert svc.projection.rebuild_as_of("hist", 5).balance_cents == 1_900
