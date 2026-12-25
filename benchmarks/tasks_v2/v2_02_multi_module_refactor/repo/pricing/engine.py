"""Order pricing orchestrator combining currency, discounts, shipping, and tax."""

from __future__ import annotations

from decimal import Decimal

from pricing.currency import convert_currency
from pricing.discounts import apply_coupons
from pricing.models import Order, PriceBreakdown, ShippingPolicy, TaxPolicy
from pricing.shipping import compute_shipping
from pricing.tax import compute_tax


def price_order(
    order: Order,
    shipping_policy: ShippingPolicy | None = None,
    tax_policy: TaxPolicy | None = None,
    fx_to_usd: dict[str, Decimal] | None = None,
) -> PriceBreakdown:
    """Compute a complete PriceBreakdown for an order."""
    ship_pol = shipping_policy if shipping_policy is not None else ShippingPolicy()
    tax_pol = tax_policy if tax_policy is not None else TaxPolicy()
    target_currency = order.currency.upper()

    raw_subtotal_cents = 0
    total_weight_grams = 0
    total_items = 0
    for item in order.items:
        unit_cents = convert_currency(
            item.unit_price.cents,
            item.unit_price.currency,
            target_currency,
            fx_to_usd,
        )
        raw_subtotal_cents += unit_cents * item.quantity
        total_weight_grams += item.weight_grams * item.quantity
        total_items += item.quantity

    discount_cents, coupon_discounts = apply_coupons(
        raw_subtotal_cents,
        order.coupons,
        target_currency,
        fx_to_usd,
    )
    discounted_subtotal_cents = max(0, raw_subtotal_cents - discount_cents)

    shipping_cents, free_shipping_applied = compute_shipping(
        subtotal_cents=raw_subtotal_cents,
        total_weight_grams=total_weight_grams,
        policy=ship_pol,
        order_currency=target_currency,
        item_count=total_items,
        fx_to_usd=fx_to_usd,
    )

    tax_cents = compute_tax(discounted_subtotal_cents, shipping_cents, tax_pol)
    total_cents = discounted_subtotal_cents + shipping_cents + tax_cents

    return PriceBreakdown(
        currency=target_currency,
        raw_subtotal_cents=raw_subtotal_cents,
        discount_cents=discount_cents,
        discounted_subtotal_cents=discounted_subtotal_cents,
        shipping_cents=shipping_cents,
        tax_cents=tax_cents,
        total_cents=total_cents,
        free_shipping_applied=free_shipping_applied,
        coupon_discounts=coupon_discounts,
    )
