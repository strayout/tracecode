"""Hidden regression and edge-case tests for RBAC/ABAC policy engine."""

import pytest

from authz import (
    AccessRequest,
    Condition,
    CycleDetectedError,
    Effect,
    PolicyAuditor,
    PolicyEngine,
    PolicyRule,
    match_resource,
)


def test_deny_override_across_multiple_direct_roles_and_abac_conditions():
    engine = PolicyEngine()
    engine.define_role(
        "admin",
        [PolicyRule("r-admin-allow", Effect.ALLOW, ("*",), ("**",))],
    )
    engine.define_role(
        "restricted_ip",
        [
            PolicyRule(
                "r-deny-external-write",
                Effect.DENY,
                ("db:write", "db:delete"),
                ("clusters/prod/**",),
                conditions=(Condition("ctx.network", "ne", "corp-vpn"),),
            )
        ],
    )
    engine.register_principal("svc-ops", roles=["admin", "restricted_ip"])

    # On corp VPN -> deny condition does not match -> ALLOW
    d_vpn = engine.evaluate(
        AccessRequest("svc-ops", "db:write", "clusters/prod/orders", context={"network": "corp-vpn"})
    )
    assert d_vpn.allowed is True

    # Off corp VPN -> explicit DENY overrides admin's ALLOW
    d_ext = engine.evaluate(
        AccessRequest("svc-ops", "db:write", "clusters/prod/orders", context={"network": "public"})
    )
    assert d_ext.allowed is False
    assert "r-deny-external-write" in d_ext.matched_rule_ids


def test_wildcard_matching_edge_cases():
    # Single-segment prefix/suffix wildcards
    assert match_resource("buckets/prod-*/logs", "buckets/prod-us/logs") is True
    assert match_resource("buckets/prod-*/logs", "buckets/prod-us/east/logs") is False
    assert match_resource("buckets/prod-*/logs", "buckets/dev-us/logs") is False

    # Multi-segment ** at beginning, middle, and end
    assert match_resource("**/secrets", "secrets") is True
    assert match_resource("**/secrets", "a/b/c/secrets") is True
    assert match_resource("org/**", "org") is True
    assert match_resource("org/**", "org/team/repo") is True
    assert match_resource("org/**", "org2/team") is False

    # Regex metacharacters escaped cleanly
    assert match_resource("files/report(2026)+v1.0.csv", "files/report(2026)+v1.0.csv") is True
    assert match_resource("files/report(2026)+v1.0.csv", "files/report2026v1X0Ycsv") is False
    assert match_resource("items/[a-z]/data", "items/[a-z]/data") is True
    assert match_resource("items/[a-z]/data", "items/q/data") is False


def test_cache_invalidation_across_deep_inheritance_and_edge_mutations():
    engine = PolicyEngine()
    engine.define_role("l0", [])
    engine.define_role("l1", [])
    engine.define_role("l2", [])
    engine.define_role("l3", [])
    engine.add_inheritance("l3", "l2")
    engine.add_inheritance("l2", "l1")
    engine.add_inheritance("l1", "l0")
    engine.register_principal("u1", roles=["l3"])

    req = AccessRequest("u1", "kv:get", "ns/alpha/key")
    # Initially default-denied and cached
    assert engine.evaluate(req).allowed is False
    assert engine.evaluate(req).cached is True

    # Add ALLOW rule to root ancestor l0 -> u1's cached deny MUST invalidate!
    engine.add_rule("l0", PolicyRule("allow-kv", Effect.ALLOW, ("kv:get",), ("ns/*/key",)))
    d1 = engine.evaluate(req)
    assert d1.cached is False
    assert d1.allowed is True
    assert engine.evaluate(req).cached is True

    # Remove mid-chain inheritance l2 -> l1 -> u1 loses l0 access immediately
    engine.remove_inheritance("l2", "l1")
    d2 = engine.evaluate(req)
    assert d2.cached is False
    assert d2.allowed is False

    # Re-add inheritance l2 -> l1 -> u1 regains access immediately
    engine.add_inheritance("l2", "l1")
    d3 = engine.evaluate(req)
    assert d3.cached is False
    assert d3.allowed is True


def test_cycle_detection_and_auditor_conflict_reporting():
    engine = PolicyEngine()
    engine.define_role("r1", [PolicyRule("a1", Effect.ALLOW, ("s3:get",), ("data/**",))])
    engine.define_role("r2", [PolicyRule("d2", Effect.DENY, ("s3:get",), ("data/pii/*",))])
    engine.add_inheritance("r2", "r1")
    with pytest.raises(CycleDetectedError):
        engine.add_inheritance("r1", "r2")

    engine.register_principal("analyst", roles=["r2"])
    auditor = PolicyAuditor(engine)
    conflicts = auditor.find_conflicts("analyst", ["s3:get"], ["data/pii/ssn", "data/public/readme"])
    assert len(conflicts) == 1
    assert conflicts[0].resource == "data/pii/ssn"
    assert conflicts[0].allow_rules == ("a1",)
    assert conflicts[0].deny_rules == ("d2",)
