"""Core RBAC/ABAC policy evaluation engine."""

from __future__ import annotations

from authz.cache import DecisionCache
from authz.hierarchy import RoleGraph
from authz.matcher import evaluate_conditions, match_action, match_resource
from authz.models import AccessRequest, Decision, Effect, PolicyRule, Principal, Role


class PolicyEngine:
    """Evaluates access requests over roles, inheritance hierarchies, and ABAC conditions."""

    def __init__(self, *, cache_size: int = 1024) -> None:
        self._roles: dict[str, Role] = {}
        self._principals: dict[str, Principal] = {}
        self.graph = RoleGraph()
        self.cache = DecisionCache(max_entries=cache_size)

    def define_role(
        self,
        role_id: str,
        rules: list[PolicyRule] | None = None,
        *,
        description: str = "",
    ) -> Role:
        role = Role(role_id=role_id, rules=list(rules or []), description=description)
        self._roles[role_id] = role
        self.graph.ensure_node(role_id)
        self.cache.invalidate_role(role_id)
        return role

    def update_role_rules(self, role_id: str, rules: list[PolicyRule]) -> Role:
        if role_id not in self._roles:
            raise KeyError(f"Unknown role: {role_id}")
        self._roles[role_id].rules = list(rules)
        self.cache.invalidate_role(role_id)
        return self._roles[role_id]

    def add_rule(self, role_id: str, rule: PolicyRule) -> None:
        if role_id not in self._roles:
            raise KeyError(f"Unknown role: {role_id}")
        self._roles[role_id].rules.append(rule)
        self.cache.invalidate_role(role_id)

    def add_inheritance(self, child_role: str, parent_role: str) -> None:
        if child_role not in self._roles or parent_role not in self._roles:
            raise KeyError(f"Both roles must exist: {child_role!r}, {parent_role!r}")
        self.graph.add_inheritance(child_role, parent_role)
        self.cache.invalidate_role(child_role)

    def remove_inheritance(self, child_role: str, parent_role: str) -> None:
        self.graph.remove_inheritance(child_role, parent_role)
        self.cache.invalidate_role(child_role)

    def register_principal(
        self,
        principal_id: str,
        *,
        roles: set[str] | list[str] | None = None,
        attributes: dict[str, object] | None = None,
    ) -> Principal:
        p = Principal(
            principal_id=principal_id,
            roles=set(roles or ()),
            attributes=dict(attributes or {}),
        )
        self._principals[principal_id] = p
        self.cache.invalidate_principal(principal_id)
        return p

    def assign_role(self, principal_id: str, role_id: str) -> None:
        if principal_id not in self._principals:
            raise KeyError(f"Unknown principal: {principal_id}")
        if role_id not in self._roles:
            raise KeyError(f"Unknown role: {role_id}")
        self._principals[principal_id].roles.add(role_id)
        self.cache.invalidate_principal(principal_id)

    def revoke_role(self, principal_id: str, role_id: str) -> None:
        if principal_id not in self._principals:
            raise KeyError(f"Unknown principal: {principal_id}")
        self._principals[principal_id].roles.discard(role_id)
        self.cache.invalidate_principal(principal_id)

    def get_role(self, role_id: str) -> Role | None:
        return self._roles.get(role_id)

    def get_principal(self, principal_id: str) -> Principal | None:
        return self._principals.get(principal_id)

    def list_roles(self) -> list[Role]:
        return [self._roles[k] for k in sorted(self._roles)]

    @staticmethod
    def _rule_matches(rule: PolicyRule, req: AccessRequest, principal: Principal) -> bool:
        action_ok = any(match_action(pat, req.action) for pat in rule.actions)
        if not action_ok:
            return False
        resource_ok = any(match_resource(pat, req.resource) for pat in rule.resources)
        if not resource_ok:
            return False
        if rule.conditions and not evaluate_conditions(rule.conditions, principal, req.context):
            return False
        return True

    def evaluate(self, req: AccessRequest, *, use_cache: bool = True) -> Decision:
        if use_cache:
            cached = self.cache.get(req)
            if cached is not None:
                return cached

        principal = self._principals.get(req.principal_id)
        if principal is None:
            decision = Decision(
                allowed=False,
                effect=Effect.DENY,
                matched_rule_ids=(),
                effective_roles=(),
                reason="unknown_principal",
                cached=False,
            )
            return decision

        effective_roles = self.graph.expand_roles(principal.roles)
        decision: Decision | None = None
        for role_id in effective_roles:
            role = self._roles.get(role_id)
            if role is None:
                continue
            for rule in role.rules:
                if self._rule_matches(rule, req, principal):
                    allowed = rule.effect == Effect.ALLOW
                    decision = Decision(
                        allowed=allowed,
                        effect=rule.effect,
                        matched_rule_ids=(rule.rule_id,),
                        effective_roles=tuple(effective_roles),
                        reason=f"matched:{rule.rule_id}",
                        cached=False,
                    )
                    break
            if decision is not None:
                break

        if decision is None:
            decision = Decision(
                allowed=False,
                effect=Effect.DENY,
                matched_rule_ids=(),
                effective_roles=tuple(effective_roles),
                reason="default_deny",
                cached=False,
            )

        if use_cache:
            self.cache.put(req, decision, principal.roles)
        return decision
