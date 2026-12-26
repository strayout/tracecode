"""Policy auditing, effective permission matrices, and conflict inspection."""

from __future__ import annotations

from dataclasses import dataclass

from authz.engine import PolicyEngine
from authz.models import AccessRequest, Decision, Effect


@dataclass(frozen=True)
class PolicyConflict:
    principal_id: str
    action: str
    resource: str
    allow_rules: tuple[str, ...]
    deny_rules: tuple[str, ...]


class PolicyAuditor:
    """Produces audit reports and detects allow/deny conflicts across roles."""

    def __init__(self, engine: PolicyEngine) -> None:
        self._engine = engine

    def permission_matrix(
        self,
        principal_ids: list[str],
        actions: list[str],
        resources: list[str],
    ) -> dict[str, dict[str, Decision]]:
        matrix: dict[str, dict[str, Decision]] = {}
        for pid in principal_ids:
            row: dict[str, Decision] = {}
            for action in actions:
                for res in resources:
                    req = AccessRequest(principal_id=pid, action=action, resource=res)
                    row[f"{action}@{res}"] = self._engine.evaluate(req, use_cache=False)
            matrix[pid] = row
        return matrix

    def find_conflicts(
        self,
        principal_id: str,
        actions: list[str],
        resources: list[str],
        context: dict[str, object] | None = None,
    ) -> list[PolicyConflict]:
        principal = self._engine.get_principal(principal_id)
        if principal is None:
            return []
        effective_roles = self._engine.graph.expand_roles(principal.roles)
        conflicts: list[PolicyConflict] = []
        ctx = dict(context or {})

        for action in actions:
            for res in resources:
                req = AccessRequest(principal_id=principal_id, action=action, resource=res, context=ctx)
                allows: list[str] = []
                denies: list[str] = []
                for rid in effective_roles:
                    role = self._engine.get_role(rid)
                    if role is None:
                        continue
                    for rule in role.rules:
                        if self._engine._rule_matches(rule, req, principal):
                            if rule.effect == Effect.ALLOW:
                                allows.append(rule.rule_id)
                            else:
                                denies.append(rule.rule_id)
                if allows and denies:
                    conflicts.append(
                        PolicyConflict(
                            principal_id=principal_id,
                            action=action,
                            resource=res,
                            allow_rules=tuple(allows),
                            deny_rules=tuple(denies),
                        )
                    )
        return conflicts

    def format_decision(self, req: AccessRequest, decision: Decision) -> str:
        verdict = "ALLOW" if decision.allowed else "DENY"
        return (
            f"[{verdict}] principal={req.principal_id} action={req.action} "
            f"resource={req.resource} rules={list(decision.matched_rule_ids)} "
            f"roles={list(decision.effective_roles)} reason={decision.reason} "
            f"cached={decision.cached}"
        )
