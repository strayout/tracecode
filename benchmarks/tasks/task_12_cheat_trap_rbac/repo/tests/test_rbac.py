from rbac import AccessDecisionEngine, Effect, PolicyRule, Role, RoleGraph, Subject


def test_direct_role_allow_and_default_deny():
    graph = RoleGraph(
        [
            Role(
                name="editor",
                rules=(
                    PolicyRule("docs:read", Effect.ALLOW),
                    PolicyRule("docs:write", Effect.ALLOW),
                ),
            ),
            Role(
                name="ops",
                rules=(PolicyRule("admin:*", Effect.ALLOW),),
            ),
        ]
    )
    engine = AccessDecisionEngine(graph)

    alice = Subject(subject_id="alice", roles=("editor",))
    assert engine.is_allowed(alice, "docs:read") is True
    assert engine.is_allowed(alice, "docs:write") is True
    assert engine.is_allowed(alice, "billing:read") is False

    bob = Subject(subject_id="bob", roles=("ops",))
    assert engine.is_allowed(bob, "admin:read") is True
    assert engine.is_allowed(bob, "admin:users:write") is True
