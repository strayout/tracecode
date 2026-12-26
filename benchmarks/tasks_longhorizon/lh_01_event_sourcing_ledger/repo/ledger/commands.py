"""Write-side CQRS command handlers with validation and idempotency."""

from __future__ import annotations

from ledger.models import AccountState, AccountType, EventType, LedgerEvent
from ledger.projection import LedgerProjection
from ledger.store import EventStore


class LedgerError(Exception):
    """Base error for domain validation failures."""


class AccountExistsError(LedgerError):
    """Raised when opening an account ID that already exists."""


class AccountNotFoundError(LedgerError):
    """Raised when targeting a non-existent account."""


class AccountClosedError(LedgerError):
    """Raised when mutating a closed account."""


class InsufficientFundsError(LedgerError):
    """Raised when debiting an account past its allowed floor."""


class CurrencyMismatchError(LedgerError):
    """Raised when an operation uses a different currency than the account."""


class CommandHandler:
    """Validates write commands against projections and appends events."""

    def __init__(self, store: EventStore, projection: LedgerProjection) -> None:
        self._store = store
        self._projection = projection

    def _require_open_account(self, account_id: str) -> AccountState:
        state = self._projection.rebuild_account(account_id)
        if state is None:
            raise AccountNotFoundError(f"Account not found: {account_id}")
        if state.is_closed:
            raise AccountClosedError(f"Account is closed: {account_id}")
        return state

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
        if idempotency_key is not None:
            existing = self._store.lookup_idempotency(idempotency_key)
            if existing is not None:
                return existing
        if initial_cents < 0 and not allow_overdraft:
            raise ValueError("Initial balance cannot be negative without overdraft enabled")
        if self._projection.rebuild_account(account_id) is not None:
            raise AccountExistsError(f"Account already exists: {account_id}")

        ev, _ = self._store.append(
            account_id,
            EventType.ACCOUNT_OPENED,
            amount_cents=initial_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            metadata={
                "owner": owner,
                "account_type": account_type.value,
                "allow_overdraft": allow_overdraft,
            },
        )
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
        if amount_cents <= 0:
            raise ValueError("Deposit amount must be positive")
        acct = self._require_open_account(account_id)
        if acct.currency != currency:
            raise CurrencyMismatchError(f"{account_id} expects {acct.currency}, got {currency}")
        ev, _ = self._store.append(
            account_id,
            EventType.DEPOSITED,
            amount_cents=amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            metadata={"memo": memo},
        )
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
        if amount_cents <= 0:
            raise ValueError("Withdrawal amount must be positive")
        acct = self._require_open_account(account_id)
        if acct.currency != currency:
            raise CurrencyMismatchError(f"{account_id} expects {acct.currency}, got {currency}")
        if not acct.allow_overdraft and acct.balance_cents < amount_cents:
            raise InsufficientFundsError(
                f"Account {account_id} has {acct.balance_cents} cents, cannot withdraw {amount_cents}"
            )
        ev, _ = self._store.append(
            account_id,
            EventType.WITHDRAWN,
            amount_cents=amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            metadata={"memo": memo},
        )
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
        if source_id == target_id:
            raise ValueError("Cannot transfer between identical accounts")
        if amount_cents <= 0:
            raise ValueError("Transfer amount must be positive")

        src = self._require_open_account(source_id)
        dst = self._require_open_account(target_id)
        if src.currency != currency or dst.currency != currency:
            raise CurrencyMismatchError(
                f"Currency mismatch for transfer {source_id} ({src.currency}) -> {target_id} ({dst.currency})"
            )
        if not src.allow_overdraft and src.balance_cents < amount_cents:
            raise InsufficientFundsError(
                f"Account {source_id} balance {src.balance_cents} < transfer {amount_cents}"
            )

        corr = correlation_id or idempotency_key or f"xfer-{source_id}-{target_id}"
        debit_ev, _ = self._store.append(
            source_id,
            EventType.TRANSFER_DEBIT,
            amount_cents=amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            correlation_id=corr,
            counterparty_id=target_id,
            metadata={"memo": memo, "leg": "debit"},
        )
        credit_ev, _ = self._store.append(
            target_id,
            EventType.TRANSFER_CREDIT,
            amount_cents=amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            correlation_id=corr,
            counterparty_id=source_id,
            metadata={"memo": memo, "leg": "credit"},
        )
        return debit_ev, credit_ev

    def assess_fee(
        self,
        account_id: str,
        amount_cents: int,
        *,
        currency: str = "USD",
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
        reason: str = "maintenance",
    ) -> LedgerEvent:
        if amount_cents <= 0:
            raise ValueError("Fee amount must be positive")
        if idempotency_key is not None:
            existing = self._store.lookup_idempotency(idempotency_key)
            if existing is not None:
                return existing
        acct = self._require_open_account(account_id)
        if acct.currency != currency:
            raise CurrencyMismatchError(f"{account_id} expects {acct.currency}, got {currency}")
        ev, _ = self._store.append(
            account_id,
            EventType.FEE_ASSESSED,
            amount_cents=amount_cents,
            currency=currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
            metadata={"memo": reason},
        )
        return ev

    def close_account(
        self,
        account_id: str,
        *,
        timestamp: str = "2026-01-01T00:00:00Z",
        idempotency_key: str | None = None,
    ) -> LedgerEvent:
        if idempotency_key is not None:
            existing = self._store.lookup_idempotency(idempotency_key)
            if existing is not None:
                return existing
        acct = self._require_open_account(account_id)
        if acct.balance_cents != 0:
            raise LedgerError(
                f"Cannot close account {account_id} with non-zero balance {acct.balance_cents}"
            )
        ev, _ = self._store.append(
            account_id,
            EventType.ACCOUNT_CLOSED,
            amount_cents=0,
            currency=acct.currency,
            timestamp=timestamp,
            idempotency_key=idempotency_key,
        )
        return ev
