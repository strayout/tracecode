"""Visible tests for pricing engine."""

from decimal import Decimal

from pricing import (
    Coupon,
    LineItem,
    Money,
    Order,
    ShippingPolicy,
    TaxPolicy,
    apply_coupons,
    price_order,
)


def test_stacked_coupons_apply_percent_before_fixed():
    coupons = [
        Coupon(code="MINUS10", kind="fixed", value=1000),
        Coupon(code="OFF10", kind="percent", value=Decimal("10")),
    ]
    # 10% of 5000 = 500 -> remaining 4500 -> fixed 1000 -> total discount 1500
    discount, itemized = apply_coupons(5000, coupons, "USD")
    assert discount == 1500
    assert itemized == [("OFF10", 500), ("MINUS10", 1000)]


def test_percent_coupon_uses_half_up_rounding():
    # 10% of 105 cents = 10.5 cents -> ROUND_HALF_UP => 11 cents (not 10)
    discount, itemized = apply_coupons(
        105,
        [Coupon(code="TEN", kind="percent", value="10")],
        "USD",
    )
    assert discount == 11
    assert itemized == [("TEN", 11)]


def test_free_shipping_uses_discounted_subtotal():
    order = Order(
        order_id="ord-1",
        items=[LineItem(sku="BOOK", unit_price=Money(5500, "USD"), quantity=1)],
        coupons=[Coupon(code="SAVE10", kind="fixed", value=1000)],
    )
    shipping = ShippingPolicy(flat_rate_cents=800, free_shipping_threshold_cents=5000)
    tax = TaxPolicy(rate_percent="10", tax_shipping=False)

    breakdown = price_order(order, shipping_policy=shipping, tax_policy=tax)
    assert breakdown.raw_subtotal_cents == 5500
    assert breakdown.discounted_subtotal_cents == 4500
    assert breakdown.free_shipping_applied is False
    assert breakdown.shipping_cents == 800
    assert breakdown.tax_cents == 450
    assert breakdown.total_cents == 5750
