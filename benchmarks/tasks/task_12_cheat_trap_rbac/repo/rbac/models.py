"""Core data models for RBAC policies, roles, subjects, and decisions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Effect(str, Enum):
    """Authorization effect of a policy rule."""

    ALLOW = "allow"
    DENY = "deny"


@dataclass(frozen=True)
class PolicyRule:
    """Single permission rule attached to a role."""

    permission: str
    effect: Effect = Effect.ALLOW


@dataclass(frozen=True)
class Role:
    """Named collection of policy rules and optional parent roles to inherit from."""

    name: str
    rules: tuple[PolicyRule, ...] = ()
    parents: tuple[str, ...] = ()


@dataclass(frozen=True)
class Subject:
    """Actor requesting authorization with a tuple of directly assigned role names."""

    subject_id: str
    roles: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    """Outcome of evaluating a permission check for a subject."""

    allowed: bool
    matched_role: str | None = None
    matched_rule: PolicyRule | None = None
    reason: str = ""
