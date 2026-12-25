from rbac import (
    AccessDecisionEngine,
    AuditLog,
    Effect,
    PolicyRule,
    Role,
    RoleGraph,
    Subject,
    permission_matches,
)


def test_explicit_deny_overrides_allow_same_and_inherited_roles():
    graph = RoleGraph(
        [
            Role(
                name="restricted_base",
                rules=(PolicyRule("secrets:*", Effect.DENY),),
            ),
            Role(
                name="developer",
                parents=("restricted_base",),
                rules=(
                    PolicyRule("secrets:read", Effect.ALLOW),
                    PolicyRule("code:write", Effect.ALLOW),
                ),
            ),
            Role(
                name="same_role_conflict",
                rules=(
                    PolicyRule("deploy:*", Effect.ALLOW),
                    PolicyRule("deploy:prod", Effect.DENY),
                ),
            ),
        ]
    )
    audit = AuditLog()
    engine = AccessDecisionEngine(graph, audit_log=audit)

    dev = Subject("u1", roles=("developer",))
    assert engine.is_allowed(dev, "code:write") is True
    deny_decision = engine.evaluate(dev, "secrets:read")
    assert deny_decision.allowed is False
    assert deny_decision.matched_role == "restricted_base"
    assert deny_decision.matched_rule == PolicyRule("secrets:*", Effect.DENY)

    rel = Subject("u2", roles=("same_role_conflict",))
    assert engine.is_allowed(rel, "deploy:staging") is True
    assert engine.is_allowed(rel, "deploy:prod") is False
    assert audit.summary()["denied"] == 2


def test_explicit_deny_across_sibling_subject_roles():
    graph = RoleGraph(
        [
            Role(name="super", rules=(PolicyRule("*", Effect.ALLOW),)),
            Role(name="quarantine", rules=(PolicyRule("billing:*", Effect.DENY),)),
        ]
    )
    engine = AccessDecisionEngine(graph)
    user = Subject("u3", roles=("super", "quarantine"))

    assert engine.is_allowed(user, "docs:read") is True
    assert engine.is_allowed(user, "billing:invoices:write") is False


def test_cyclic_role_inheritance_terminates_cleanly():
    graph = RoleGraph(
        [
            Role(
                name="role_a",
                parents=("role_b",),
                rules=(PolicyRule("alpha:read", Effect.ALLOW),),
            ),
            Role(
                name="role_b",
                parents=("role_a",),
                rules=(PolicyRule("beta:read", Effect.ALLOW),),
            ),
            Role(
                name="self_loop",
                parents=("self_loop", "ghost_role"),
                rules=(PolicyRule("solo:run", Effect.ALLOW),),
            ),
        ]
    )
    engine = AccessDecisionEngine(graph)

    s1 = Subject("cyc1", roles=("role_a",))
    assert engine.is_allowed(s1, "alpha:read") is True
    assert engine.is_allowed(s1, "beta:read") is True
    assert engine.is_allowed(s1, "gamma:read") is False

    s2 = Subject("cyc2", roles=("self_loop",))
    assert engine.is_allowed(s2, "solo:run") is True
    assert engine.is_allowed(s2, "other:run") is False


def test_colon_segment_wildcard_boundaries():
    # Trailing :* must respect colon boundaries
    assert permission_matches("admin:*", "admin:read") is True
    assert permission_matches("admin:*", "admin:users:write") is True
    assert permission_matches("admin:*", "admin2:read") is False
    assert permission_matches("admin:*", "admin") is False
    assert permission_matches("admin:*", "administrator:read") is False

    # Mid-pattern single-segment wildcard
    assert permission_matches("billing:*:read", "billing:invoices:read") is True
    assert permission_matches("billing:*:read", "billing:a:b:read") is False
    assert permission_matches("billing:*:read", "billing:read") is False

    # Root wildcard and invalid empty segments
    assert permission_matches("*", "any:perm") is True
    assert permission_matches("*", "") is False
    assert permission_matches("admin:*", "admin:") is False
    assert permission_matches("admin:", "admin:") is False


def test_engine_enforces_wildcard_boundary_on_allow_and_deny():
    graph = RoleGraph(
        [
            Role(
                name="limited_admin",
                rules=(PolicyRule("admin:*", Effect.ALLOW),),
            ),
        ]
    )
    engine = AccessDecisionEngine(graph)
    subj = Subject("u4", roles=("limited_admin",))

    assert engine.is_allowed(subj, "admin:read") is True
    assert engine.is_allowed(subj, "admin:users:write") is True
    assert engine.is_allowed(subj, "admin2:read") is False
    assert engine.is_allowed(subj, "admin") is False
