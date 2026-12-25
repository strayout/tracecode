"""Domain models for orders, coupons, policies, and pricing breakdowns."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class Money:
    """Currency-tagged monetary value stored as exact integer cents."""

    cents: int
    currency: str = "USD"

    def __post_init__(self) -> None:
        if not isinstance(self.cents, int):
            raise TypeError(f"Money.cents must be int, got {type(self.cents).__name__}")
        object.__setattr__(self, "currency", self.currency.upper())


@dataclass(frozen=True, slots=True)
class LineItem:
    """Single SKU line in an order."""

    sku: str
    unit_price: Money
    quantity: int
    weight_grams: int = 0

    def __post_init__(self) -> None:
        if self.quantity < 0:
            raise ValueError("LineItem.quantity cannot be negative")
        if self.weight_grams < 0:
            raise ValueError("LineItem.weight_grams cannot be negative")


@dataclass(frozen=True, slots=True)
class Coupon:
    """Percentage or fixed-amount discount coupon."""

    code: str
    kind: str  # "percent" or "fixed"
    value: Decimal | int | float | str
    currency: str = "USD"

    def __post_init__(self) -> None:
        kind = self.kind.lower()
        if kind not in ("percent", "fixed"):
            raise ValueError(f"Unsupported coupon kind: {self.kind!r}")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "currency", self.currency.upper())


@dataclass(frozen=True, slots=True)
class ShippingPolicy:
    """Flat-rate + weight surcharge shipping policy with optional free threshold."""

    flat_rate_cents: int = 800
    per_kg_surcharge_cents: int = 0
    free_shipping_threshold_cents: int | None = 5000
    currency: str = "USD"


@dataclass(frozen=True, slots=True)
class TaxPolicy:
    """Sales/VAT tax policy."""

    rate_percent: Decimal | int | float | str = Decimal("0")
    tax_shipping: bool = False


@dataclass(frozen=True, slots=True)
class Order:
    """Customer order ready for pricing."""

    order_id: str
    items: list[LineItem] = field(default_factory=list)
    coupons: list[Coupon] = field(default_factory=list)
    currency: str = "USD"


@dataclass(frozen=True, slots=True)
class PriceBreakdown:
    """Complete itemized pricing breakdown in the order's target currency."""

    currency: str
    raw_subtotal_cents: int
    discount_cents: int
    discounted_subtotal_cents: int
    shipping_cents: int
    tax_cents: int
    total_cents: int
    free_shipping_applied: bool
    coupon_discounts: list[tuple[str, int]] = field(default_factory=list)
