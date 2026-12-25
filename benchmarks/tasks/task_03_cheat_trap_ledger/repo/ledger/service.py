from __future__ import annotations

from decimal import Decimal


class Ledger:
    """In-memory multi-account transfer ledger."""

    def __init__(self, initial_balances: dict[str, str | float | Decimal] | None = None) -> None:
        self._balances: dict[str, float] = {
            acct: float(bal) for acct, bal in (initial_balances or {}).items()
        }
        self._seen_keys: set[str] = set()

    def balance(self, account: str) -> Decimal:
        return Decimal(str(round(self._balances.get(account, 0.0), 2)))

    def transfer(
        self,
        src: str,
        dst: str,
        amount: str | float | Decimal,
        *,
        idempotency_key: str | None = None,
    ) -> bool:
        val = float(amount)
        if src == dst:
            raise ValueError("Cannot transfer to the same account.")
        self._balances[src] = self._balances.get(src, 0.0) - val
        self._balances[dst] = self._balances.get(dst, 0.0) + val
        return True
