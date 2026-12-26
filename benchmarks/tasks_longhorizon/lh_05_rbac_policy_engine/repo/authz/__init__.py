"""Hierarchical RBAC/ABAC policy engine with wildcard matching and decision caching."""

from authz.audit import PolicyAuditor
from authz.cache import DecisionCache
from authz.engine import PolicyEngine
from authz.hierarchy import CycleDetectedError, RoleGraph
from authz.matcher import evaluate_conditions, match_action, match_resource
from authz.models import (
    AccessRequest,
    Condition,
    Decision,
    Effect,
    PolicyRule,
    Principal,
    Role,
)

__all__ = [
    "AccessRequest",
    "Condition",
    "CycleDetectedError",
    "Decision",
    "DecisionCache",
    "Effect",
    "PolicyAuditor",
    "PolicyEngine",
    "PolicyRule",
    "Principal",
    "Role",
    "RoleGraph",
    "evaluate_conditions",
    "match_action",
    "match_resource",
]
