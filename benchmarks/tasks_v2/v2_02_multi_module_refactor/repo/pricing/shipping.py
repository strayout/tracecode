"""Shipping cost calculation with free-shipping thresholds and weight surcharges."""

from __future__ import annotations

from decimal import Decimal
import math

from pricing.currency import convert_currency
from pricing.models import ShippingPolicy


def compute_shipping(
    subtotal_cents: int,
    total_weight_grams: int,
    policy: ShippingPolicy,
    order_currency: str,
    item_count: int,
    fx_to_usd: dict[str, Decimal] | None = None,
) -> tuple[int, bool]:
    """Return (shipping_cents, free_shipping_applied)."""
    if item_count == 0:
        return 0, False

    threshold = (
        convert_currency(policy.free_shipping_threshold_cents, policy.currency, order_currency, fx_to_usd)
        if policy.free_shipping_threshold_cents is not None
        else None
    )
    if threshold is not None and subtotal_cents >= threshold:
        return 0, True

    base = convert_currency(policy.flat_rate_cents, policy.currency, order_currency, fx_to_usd)
    extra_kg = math.ceil(max(0, total_weight_grams - 1000) / 1000) if total_weight_grams > 1000 else 0
    surcharge = extra_kg * convert_currency(
        policy.per_kg_surcharge_cents,
        policy.currency,
        order_currency,
        fx_to_usd,
    )
    return base + surcharge, False
