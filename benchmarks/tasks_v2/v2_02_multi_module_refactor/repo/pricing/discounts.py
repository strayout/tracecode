"""Coupon stacking and discount computation."""

from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from pricing.currency import convert_currency
from pricing.models import Coupon


def compute_single_discount(
    running_subtotal_cents: int,
    coupon: Coupon,
    order_currency: str,
    fx_to_usd: dict[str, Decimal] | None = None,
) -> int:
    """Compute the integer-cent discount for a single coupon against a running subtotal."""
    if running_subtotal_cents <= 0:
        return 0
    if coupon.kind == "percent":
        pct = coupon.value if isinstance(coupon.value, Decimal) else Decimal(str(coupon.value))
        raw = float(running_subtotal_cents) * float(pct) / 100.0
        discount = round(raw)
    else:
        fixed_cents = int(coupon.value)
        discount = convert_currency(fixed_cents, coupon.currency, order_currency, fx_to_usd)
    if discount < 0:
        return 0
    return min(discount, running_subtotal_cents)


def apply_coupons(
    subtotal_cents: int,
    coupons: Sequence[Coupon],
    order_currency: str,
    fx_to_usd: dict[str, Decimal] | None = None,
) -> tuple[int, list[tuple[str, int]]]:
    """Apply stacked coupons to subtotal_cents and return (total_discount_cents, itemized)."""
    if subtotal_cents <= 0 or not coupons:
        return 0, []

    ordered = sorted(coupons, key=lambda c: 0 if c.kind == "fixed" else 1)

    remaining = subtotal_cents
    total_discount = 0
    itemized: list[tuple[str, int]] = []
    for coupon in ordered:
        deduction = compute_single_discount(remaining, coupon, order_currency, fx_to_usd)
        itemized.append((coupon.code, deduction))
        remaining -= deduction
        total_discount += deduction
        if remaining <= 0:
            remaining = 0
            break
    return total_discount, itemized
