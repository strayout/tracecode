"""Core domain models for the event-sourced accounting ledger."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AccountType(str, Enum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"


class EventType(str, Enum):
    ACCOUNT_OPENED = "account_opened"
    DEPOSITED = "deposited"
    WITHDRAWN = "withdrawn"
    TRANSFER_DEBIT = "transfer_debit"
    TRANSFER_CREDIT = "transfer_credit"
    ACCOUNT_CLOSED = "account_closed"
    FEE_ASSESSED = "fee_assessed"


@dataclass(frozen=True)
class Money:
    """Exact minor-unit monetary value (e.g. cents)."""

    amount_cents: int
    currency: str = "USD"

    def __post_init__(self) -> None:
        if not isinstance(self.amount_cents, int):
            raise TypeError("amount_cents must be an integer")
        if not self.currency or len(self.currency) != 3:
            raise ValueError(f"Invalid ISO currency code: {self.currency!r}")

    def __add__(self, other: Money) -> Money:
        self._check_currency(other)
        return Money(self.amount_cents + other.amount_cents, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check_currency(other)
        return Money(self.amount_cents - other.amount_cents, self.currency)

    def _check_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            raise ValueError(f"Currency mismatch: {self.currency} vs {other.currency}")

    def formatted(self) -> str:
        sign = "-" if self.amount_cents < 0 else ""
        abs_val = abs(self.amount_cents)
        return f"{sign}{self.currency} {abs_val // 100}.{abs_val % 100:02d}"


@dataclass(frozen=True)
class LedgerEvent:
    """Immutable domain event stored in an account stream."""

    event_id: str
    stream_id: str
    sequence: int
    event_type: EventType
    amount_cents: int
    currency: str
    timestamp: str
    idempotency_key: str | None = None
    correlation_id: str | None = None
    counterparty_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def signed_delta(self) -> int:
        if self.event_type in (EventType.DEPOSITED, EventType.TRANSFER_CREDIT):
            return self.amount_cents
        if self.event_type in (
            EventType.WITHDRAWN,
            EventType.TRANSFER_DEBIT,
            EventType.FEE_ASSESSED,
        ):
            return -self.amount_cents
        return 0


@dataclass
class AccountState:
    """Materialized projection of a single account."""

    account_id: str
    owner: str
    account_type: AccountType
    currency: str
    balance_cents: int = 0
    last_sequence: int = 0
    is_closed: bool = False
    allow_overdraft: bool = False
    event_count: int = 0
    total_debits_cents: int = 0
    total_credits_cents: int = 0

    def clone(self) -> AccountState:
        return AccountState(
            account_id=self.account_id,
            owner=self.owner,
            account_type=self.account_type,
            currency=self.currency,
            balance_cents=self.balance_cents,
            last_sequence=self.last_sequence,
            is_closed=self.is_closed,
            allow_overdraft=self.allow_overdraft,
            event_count=self.event_count,
            total_debits_cents=self.total_debits_cents,
            total_credits_cents=self.total_credits_cents,
        )


@dataclass(frozen=True)
class Snapshot:
    """Point-in-time checkpoint for fast projection rebuilds."""

    account_id: str
    last_sequence: int
    state: AccountState
    created_at: str
    checksum: str


@dataclass(frozen=True)
class AuditLine:
    """Single formatted line in an account audit statement."""

    sequence: int
    timestamp: str
    event_type: str
    delta_cents: int
    running_balance_cents: int
    counterparty_id: str | None
    correlation_id: str | None
    memo: str


@dataclass(frozen=True)
class TrialBalance:
    """Aggregate summary verifying conservation across transfers."""

    currency: str
    account_balances: dict[str, int]
    total_balance_cents: int
    transfer_debit_total_cents: int
    transfer_credit_total_cents: int
    external_net_inflow_cents: int
    balanced: bool
