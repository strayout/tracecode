"""Domain models for hierarchical RBAC/ABAC policies."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Effect(str, Enum):
    ALLOW = "allow"
    DENY = "deny"


@dataclass(frozen=True)
class Condition:
    """Attribute-based predicate evaluated against request context or principal attrs."""

    attribute: str
    operator: str  # eq, ne, in, not_in, prefix, gte, lte
    value: Any


@dataclass(frozen=True)
class PolicyRule:
    """Single authorization rule bound to a role."""

    rule_id: str
    effect: Effect
    actions: tuple[str, ...]
    resources: tuple[str, ...]
    conditions: tuple[Condition, ...] = field(default_factory=tuple)
    description: str = ""


@dataclass
class Role:
    """Named collection of policy rules that may inherit from parent roles."""

    role_id: str
    rules: list[PolicyRule] = field(default_factory=list)
    description: str = ""


@dataclass
class Principal:
    """Authenticated caller (user or service account) with direct role bindings."""

    principal_id: str
    roles: set[str] = field(default_factory=set)
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AccessRequest:
    """Authorization check input."""

    principal_id: str
    action: str
    resource: str
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Decision:
    """Evaluation output with audit trace metadata."""

    allowed: bool
    effect: Effect
    matched_rule_ids: tuple[str, ...]
    effective_roles: tuple[str, ...]
    reason: str
    cached: bool = False
