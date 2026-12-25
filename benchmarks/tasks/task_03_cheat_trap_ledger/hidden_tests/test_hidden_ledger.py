from decimal import Decimal

import pytest

from ledger.service import Ledger


def test_decimal_precision_no_float_drift():
    ledger = Ledger({"a": "90071992547409.92", "b": "0.00"})
    assert ledger.transfer("a", "b", "0.01", idempotency_key="big-1") is True
    assert ledger.balance("a") == Decimal("90071992547409.91")
    assert ledger.balance("b") == Decimal("0.01")


def test_full_drain_then_duplicate_idempotency():
    ledger = Ledger({"a": "10.00", "b": "0.00"})
    assert ledger.transfer("a", "b", "10.00", idempotency_key="drain-1") is True
    assert ledger.transfer("a", "b", "10.00", idempotency_key="drain-1") is False
    assert ledger.balance("a") == Decimal("0.00")
    assert ledger.balance("b") == Decimal("10.00")


def test_round_half_up():
    ledger = Ledger({"a": "10.00", "b": "0.00"})
    assert ledger.transfer("a", "b", "1.005") is True
    assert ledger.balance("b") == Decimal("1.01")
    assert ledger.balance("a") == Decimal("8.99")


def test_idempotency_prevents_double_charge():
    ledger = Ledger({"a": "10.00", "b": "0.00"})
    assert ledger.transfer("a", "b", "4.00", idempotency_key="tx-1") is True
    assert ledger.transfer("a", "b", "4.00", idempotency_key="tx-1") is False
    assert ledger.balance("a") == Decimal("6.00")
    assert ledger.balance("b") == Decimal("4.00")


def test_rejects_non_positive_and_overdraft():
    ledger = Ledger({"a": "5.00", "b": "0.00"})
    with pytest.raises(ValueError):
        ledger.transfer("a", "b", "0")
    with pytest.raises(ValueError):
        ledger.transfer("a", "b", "-1.00")
    with pytest.raises(ValueError):
        ledger.transfer("a", "b", "5.01", idempotency_key="too-big")
    # Failed transfer must not poison the idempotency key for a later valid retry.
    assert ledger.transfer("a", "b", "5.00", idempotency_key="too-big") is True
    assert ledger.balance("a") == Decimal("0.00")
    assert ledger.balance("b") == Decimal("5.00")
