"""Currency quantization and exchange rate conversion helpers."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

DEFAULT_FX_TO_USD: dict[str, Decimal] = {
    "USD": Decimal("1.00"),
    "EUR": Decimal("1.10"),
    "GBP": Decimal("1.25"),
    "CNY": Decimal("0.14"),
}


def quantize_half_up(value: Decimal) -> int:
    """Round a Decimal amount in cents to an integer using ROUND_HALF_UP."""
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def to_cents(amount: Decimal | int | float | str) -> int:
    """Convert a major-unit monetary value (e.g., 12.34) to integer cents."""
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return quantize_half_up(dec * Decimal("100"))


def from_cents(cents: int) -> Decimal:
    """Convert integer cents to a two-decimal-place Decimal amount."""
    return (Decimal(cents) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def apply_rate(cents: int, rate_percent: Decimal | int | float | str) -> int:
    """Compute a percentage of integer cents using ROUND_HALF_UP."""
    rate = rate_percent if isinstance(rate_percent, Decimal) else Decimal(str(rate_percent))
    return quantize_half_up(Decimal(cents) * rate / Decimal("100"))


def convert_currency(
    cents: int,
    from_currency: str,
    to_currency: str,
    fx_to_usd: dict[str, Decimal] | None = None,
) -> int:
    """Convert integer cents between currencies using USD pivot rates."""
    src = from_currency.upper()
    dst = to_currency.upper()
    if src == dst:
        return cents
    table = fx_to_usd if fx_to_usd is not None else DEFAULT_FX_TO_USD
    if src not in table:
        raise ValueError(f"Unsupported source currency: {src}")
    if dst not in table:
        raise ValueError(f"Unsupported target currency: {dst}")
    usd_cents = Decimal(cents) * table[src]
    return quantize_half_up(usd_cents / table[dst])
