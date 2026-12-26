"""Pattern matchers for actions, hierarchical resource paths, and ABAC conditions."""

from __future__ import annotations

import re
from typing import Any

from authz.models import Condition, Principal


def match_resource(pattern: str, resource: str) -> bool:
    """Return True if `resource` path matches wildcard `pattern`."""
    if pattern == resource:
        return True
    regex = "^" + pattern.replace("**", ".*").replace("*", ".*") + "$"
    return re.match(regex, resource) is not None


def match_action(pattern: str, action: str) -> bool:
    """Match colon-separated or plain action names (e.g. 'secrets:*' or '*')."""
    if pattern == "*" or pattern == action:
        return True
    escaped = re.escape(pattern).replace(r"\*", "[^:]*")
    return re.match(f"^{escaped}$", action) is not None


def _lookup_attribute(
    attribute: str,
    principal: Principal,
    context: dict[str, Any],
) -> tuple[bool, Any]:
    if attribute.startswith("principal."):
        key = attribute[len("principal.") :]
        if key in principal.attributes:
            return True, principal.attributes[key]
        return False, None
    if attribute.startswith("ctx."):
        key = attribute[len("ctx.") :]
        if key in context:
            return True, context[key]
        return False, None
    if attribute in context:
        return True, context[attribute]
    if attribute in principal.attributes:
        return True, principal.attributes[attribute]
    return False, None


def evaluate_condition(
    cond: Condition,
    principal: Principal,
    context: dict[str, Any],
) -> bool:
    found, actual = _lookup_attribute(cond.attribute, principal, context)
    if not found:
        return False

    op = cond.operator
    target = cond.value
    if op == "eq":
        return actual == target
    if op == "ne":
        return actual != target
    if op == "in":
        return isinstance(target, (list, tuple, set, frozenset)) and actual in target
    if op == "not_in":
        return isinstance(target, (list, tuple, set, frozenset)) and actual not in target
    if op == "prefix":
        return isinstance(actual, str) and isinstance(target, str) and actual.startswith(target)
    if op == "gte":
        return isinstance(actual, (int, float)) and isinstance(target, (int, float)) and actual >= target
    if op == "lte":
        return isinstance(actual, (int, float)) and isinstance(target, (int, float)) and actual <= target
    raise ValueError(f"Unsupported condition operator: {op!r}")


def evaluate_conditions(
    conditions: tuple[Condition, ...],
    principal: Principal,
    context: dict[str, Any],
) -> bool:
    return all(evaluate_condition(c, principal, context) for c in conditions)
