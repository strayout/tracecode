"""Visible tests for miniyaml anchor, alias, and merge-key parser."""

from miniyaml import load_yaml


def test_block_anchor_and_merge_explicit_override():
    doc = """
defaults: &base
  host: localhost
  port: 5432
  ssl: false

production:
  <<: *base
  host: db.prod.internal
  ssl: true
"""
    data = load_yaml(doc)
    assert data["defaults"] == {"host": "localhost", "port": 5432, "ssl": False}
    assert data["production"] == {"host": "db.prod.internal", "port": 5432, "ssl": True}


def test_sequence_merge_precedence_earlier_wins_and_explicit_beats_all():
    doc = """
a: &first
  timeout: 10
  retries: 3
  region: us-east

b: &second
  timeout: 30
  retries: 5
  tier: standard

service:
  retries: 1
  <<: [*first, *second]
"""
    data = load_yaml(doc)
    assert data["service"] == {
        "timeout": 10,
        "retries": 1,
        "region": "us-east",
        "tier": "standard",
    }


def test_alias_expansion_returns_independent_deep_copies():
    doc = """
template: &tpl
  tags:
    - core
    - v1
  limits:
    cpu: 2

svc_a: *tpl
svc_b: *tpl
"""
    data = load_yaml(doc)
    data["svc_a"]["tags"].append("custom")
    data["svc_a"]["limits"]["cpu"] = 8
    assert data["svc_b"]["tags"] == ["core", "v1"]
    assert data["svc_b"]["limits"]["cpu"] == 2
    assert data["template"]["limits"]["cpu"] == 2
