"""Hidden regression and edge-case tests for pricing engine."""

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


def test_stacked_percent_then_fixed_input_order_independent_of_kind():
    c1 = Coupon(code="FIX5", kind="fixed", value=500)
    c2 = Coupon(code="P20", kind="percent", value="20")
    c3 = Coupon(code="P10", kind="percent", value="10")
    # Subtotal 10000 -> -20% (2000) => 8000 -> -10% (800) => 7200 -> -500 => 6700
    d1, items1 = apply_coupons(10000, [c1, c2, c3], "USD")
    d2, items2 = apply_coupons(10000, [c2, c1, c3], "USD")
    assert d1 == d2 == 3300
    assert items1 == items2 == [("P20", 2000), ("P10", 800), ("FIX5", 500)]


def test_half_up_ties_across_sequential_percent_coupons():
    # Step 1: 10% of 25 = 2.5 -> 3 (remaining 22)
    # Step 2: 50% of 22 = 11.0 -> 11 (remaining 11)
    # Step 3: 5% of 110 = 5.5 -> 6 (remaining 104)
    d1, _ = apply_coupons(25, [Coupon("A", "percent", "10"), Coupon("B", "percent", "50")], "USD")
    assert d1 == 14
    d2, _ = apply_coupons(110, [Coupon("C", "percent", "5")], "USD")
    assert d2 == 6
    # Even-tie check: 10% of 25 = 2.5 (banker's rounding would give 2)
    d3, _ = apply_coupons(25, [Coupon("D", "percent", "10")], "USD")
    assert d3 == 3


def test_fixed_coupons_clamp_at_zero():
    order = Order(
        order_id="ord-clamp",
        items=[LineItem(sku="PEN", unit_price=Money(1000, "USD"), quantity=1)],
        coupons=[
            Coupon("HALF", "percent", "50"),
            Coupon("BIG", "fixed", 900),
            Coupon("EXTRA", "fixed", 200),
        ],
    )
    shipping = ShippingPolicy(flat_rate_cents=700, free_shipping_threshold_cents=500)
    tax = TaxPolicy(rate_percent="10", tax_shipping=True)
    b = price_order(order, shipping_policy=shipping, tax_policy=tax)
    assert b.discount_cents == 1000
    assert b.discounted_subtotal_cents == 0
    assert b.free_shipping_applied is False
    assert b.shipping_cents == 700
    assert b.tax_cents == 70
    assert b.total_cents == 770


def test_exact_post_discount_threshold_gets_free_shipping():
    order = Order(
        order_id="ord-eq",
        items=[LineItem(sku="LAMP", unit_price=Money(6000, "USD"), quantity=1, weight_grams=2500)],
        coupons=[Coupon("SAVE10", "fixed", 1000)],
    )
    shipping = ShippingPolicy(
        flat_rate_cents=800,
        per_kg_surcharge_cents=300,
        free_shipping_threshold_cents=5000,
    )
    b = price_order(order, shipping_policy=shipping)
    assert b.discounted_subtotal_cents == 5000
    assert b.free_shipping_applied is True
    assert b.shipping_cents == 0
    assert b.total_cents == 5000


def test_just_below_post_discount_threshold_charges_shipping_with_weight():
    order = Order(
        order_id="ord-below",
        items=[LineItem(sku="LAMP", unit_price=Money(6000, "USD"), quantity=1, weight_grams=2500)],
        coupons=[Coupon("SAVE1001", "fixed", 1001)],
    )
    shipping = ShippingPolicy(
        flat_rate_cents=800,
        per_kg_surcharge_cents=300,
        free_shipping_threshold_cents=5000,
    )
    b = price_order(order, shipping_policy=shipping)
    assert b.discounted_subtotal_cents == 4999
    assert b.free_shipping_applied is False
    # 2500g => 2 extra kg above 1000g => 800 + 2*300 = 1400
    assert b.shipping_cents == 1400
    assert b.total_cents == 6399


def test_empty_order_has_zero_shipping_and_tax():
    order = Order(order_id="ord-empty", items=[], coupons=[Coupon("X", "fixed", 500)])
    b = price_order(order, ShippingPolicy(flat_rate_cents=900, free_shipping_threshold_cents=5000))
    assert b.raw_subtotal_cents == 0
    assert b.discount_cents == 0
    assert b.shipping_cents == 0
    assert b.free_shipping_applied is False
    assert b.tax_cents == 0
    assert b.total_cents == 0


def test_multi_currency_percent_and_fixed_coupons_with_shipping_threshold():
    fx = {"USD": Decimal("1.00"), "EUR": Decimal("1.10")}
    # 5000 EUR cents = 5500 USD cents
    order = Order(
        order_id="ord-fx",
        items=[LineItem(sku="KIT", unit_price=Money(5000, "EUR"), quantity=1)],
        coupons=[
            Coupon("EUR5", "fixed", 500, currency="EUR"),  # 550 USD cents
            Coupon("PCT10", "percent", "10"),             # 10% of 5500 = 550 USD cents
        ],
        currency="USD",
    )
    shipping = ShippingPolicy(flat_rate_cents=600, free_shipping_threshold_cents=5000, currency="USD")
    b = price_order(order, shipping_policy=shipping, fx_to_usd=fx)
    assert b.raw_subtotal_cents == 5500
    assert b.discount_cents == 1100
    assert b.discounted_subtotal_cents == 4400
    assert b.free_shipping_applied is False
    assert b.shipping_cents == 600
    assert b.total_cents == 5000
