from decimal import Decimal

from ledger.service import Ledger


def test_basic_transfer():
    ledger = Ledger({"alice": "10.00", "bob": "5.00"})
    assert ledger.transfer("alice", "bob", "3.25", idempotency_key="k1") is True
    assert ledger.balance("alice") == Decimal("6.75")
    assert ledger.balance("bob") == Decimal("8.25")
