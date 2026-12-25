"""Authorization decision engine evaluating RBAC role graphs and rules."""

from __future__ import annotations

from rbac.audit import AuditLog
from rbac.graph import RoleGraph
from rbac.matcher import permission_matches
from rbac.models import Decision, Effect, PolicyRule, Role, Subject


class AccessDecisionEngine:
    """Evaluates whether a Subject is permitted to perform an action."""

    def __init__(self, graph: RoleGraph, audit_log: AuditLog | None = None) -> None:
        self._graph = graph
        self._audit = audit_log

    @property
    def audit_log(self) -> AuditLog | None:
        return self._audit

    def effective_roles(self, subject: Subject) -> list[Role]:
        """Expand a subject's direct and inherited roles."""
        collected: list[Role] = []
        for role_name in subject.roles:
            self._expand_role(role_name, collected)
        return collected

    def _expand_role(self, role_name: str, out: list[Role]) -> None:
        role = self._graph.get_role(role_name)
        if role is None:
            return
        out.append(role)
        for parent_name in role.parents:
            self._expand_role(parent_name, out)

    def evaluate(self, subject: Subject, permission: str) -> Decision:
        """Compute an authorization Decision for `subject` and `permission`."""
        roles = self.effective_roles(subject)
        matched_deny: tuple[str, PolicyRule] | None = None

        for role in roles:
            for rule in role.rules:
                if not permission_matches(rule.permission, permission):
                    continue
                if rule.effect is Effect.ALLOW:
                    decision = Decision(
                        allowed=True,
                        matched_role=role.name,
                        matched_rule=rule,
                        reason=f"allowed by role {role.name!r}",
                    )
                    if self._audit is not None:
                        self._audit.record(subject.subject_id, permission, decision)
                    return decision
                if rule.effect is Effect.DENY and matched_deny is None:
                    matched_deny = (role.name, rule)

        if matched_deny is not None:
            deny_role, deny_rule = matched_deny
            decision = Decision(
                allowed=False,
                matched_role=deny_role,
                matched_rule=deny_rule,
                reason=f"explicitly denied by role {deny_role!r}",
            )
        else:
            decision = Decision(
                allowed=False,
                matched_role=None,
                matched_rule=None,
                reason="no matching allow rule",
            )

        if self._audit is not None:
            self._audit.record(subject.subject_id, permission, decision)
        return decision

    def is_allowed(self, subject: Subject, permission: str) -> bool:
        """Convenience wrapper returning only the boolean allow/deny outcome."""
        return self.evaluate(subject, permission).allowed
