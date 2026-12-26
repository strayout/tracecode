"""Visible tests for hierarchical RBAC/ABAC policy engine."""

from authz import (
    AccessRequest,
    Effect,
    PolicyEngine,
    PolicyRule,
    match_resource,
)


def test_explicit_deny_overrides_inherited_allow():
    engine = PolicyEngine()
    engine.define_role(
        "developer",
        [PolicyRule("allow-all-projects", Effect.ALLOW, ("repo:read", "repo:write"), ("projects/**",))],
    )
    engine.define_role(
        "contractor",
        [PolicyRule("deny-prod-secrets", Effect.DENY, ("repo:*",), ("projects/prod/secrets",))],
    )
    engine.add_inheritance("contractor", "developer")
    engine.register_principal("bob", roles=["contractor"])

    d_ok = engine.evaluate(AccessRequest("bob", "repo:read", "projects/staging/app"))
    assert d_ok.allowed is True

    d_denied = engine.evaluate(AccessRequest("bob", "repo:read", "projects/prod/secrets"))
    assert d_denied.allowed is False
    assert d_denied.effect == Effect.DENY
    assert "deny-prod-secrets" in d_denied.matched_rule_ids


def test_single_vs_double_wildcard_and_literal_dots():
    assert match_resource("projects/*/secrets", "projects/alpha/secrets") is True
    assert match_resource("projects/*/secrets", "projects/alpha/beta/secrets") is False
    assert match_resource("projects/**/secrets", "projects/alpha/beta/secrets") is True
    assert match_resource("projects/**/secrets", "projects/secrets") is True
    assert match_resource("api/v1.0/users", "api/v1.0/users") is True
    assert match_resource("api/v1.0/users", "api/v1X0/users") is False


def test_cache_invalidation_on_inherited_role_rule_update():
    engine = PolicyEngine()
    engine.define_role(
        "base_reader",
        [PolicyRule("r-read", Effect.ALLOW, ("doc:read",), ("docs/*",))],
    )
    engine.define_role("team_member", [])
    engine.add_inheritance("team_member", "base_reader")
    engine.register_principal("alice", roles=["team_member"])

    req = AccessRequest("alice", "doc:read", "docs/guide")
    assert engine.evaluate(req).allowed is True
    assert engine.evaluate(req).cached is True

    # Revoke read access on parent role -> alice's cached decision MUST invalidate!
    engine.update_role_rules("base_reader", [])
    d_after = engine.evaluate(req)
    assert d_after.cached is False
    assert d_after.allowed is False
