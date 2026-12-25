"""Tax computation for priced orders."""

from __future__ import annotations

from pricing.currency import apply_rate
from pricing.models import TaxPolicy


def compute_tax(
    discounted_subtotal_cents: int,
    shipping_cents: int,
    policy: TaxPolicy,
) -> int:
    """Compute integer-cent tax using the configured policy."""
    taxable_base = max(0, discounted_subtotal_cents)
    if policy.tax_shipping:
        taxable_base += max(0, shipping_cents)
    if taxable_base == 0:
        return 0
    return apply_rate(taxable_base, policy.rate_percent)
