"""Hidden regression and edge-case tests for miniyaml."""

import pytest

from miniyaml import YAMLResolveError, load_yaml


def test_chained_three_level_merges_and_nested_block_anchors():
    doc = """
base: &base
  env: dev
  db: &base_db
    host: 127.0.0.1
    port: 5432
  retries: 1

staging: &staging
  <<: *base
  env: staging
  timeout: 15

prod:
  <<: *staging
  env: prod
  db:
    <<: *base_db
    host: prod.db.local
"""
    data = load_yaml(doc)
    assert data["staging"]["retries"] == 1
    assert data["staging"]["env"] == "staging"
    assert data["prod"]["retries"] == 1
    assert data["prod"]["timeout"] == 15
    assert data["prod"]["env"] == "prod"
    assert data["prod"]["db"] == {"host": "prod.db.local", "port": 5432}
    # Ensure mutating prod.db does not mutate base.db
    data["prod"]["db"]["port"] = 6432
    assert data["base"]["db"]["port"] == 5432


def test_merge_list_three_way_precedence_regardless_of_key_position():
    doc = """
m1: &m1
  a: 1
  b: 1
m2: &m2
  b: 2
  c: 2
m3: &m3
  c: 3
  d: 3

before_explicit:
  <<: [*m1, *m2, *m3]
  b: 99

after_explicit:
  c: 88
  <<: [*m1, *m2, *m3]
"""
    data = load_yaml(doc)
    assert data["before_explicit"] == {"a": 1, "b": 99, "c": 2, "d": 3}
    assert data["after_explicit"] == {"a": 1, "b": 1, "c": 88, "d": 3}


def test_anchor_on_block_sequence_and_nested_mutability_isolation():
    doc = """
ports: &std_ports
  - 80
  - 443

web1:
  open_ports: *std_ports
web2:
  open_ports: *std_ports
"""
    data = load_yaml(doc)
    assert data["web1"]["open_ports"] == [80, 443]
    data["web1"]["open_ports"].append(8080)
    assert data["web2"]["open_ports"] == [80, 443]
    assert data["ports"] == [80, 443]


def test_undefined_alias_and_invalid_merge_target_raise():
    with pytest.raises(YAMLResolveError):
        load_yaml("a: *missing\n")
    with pytest.raises(YAMLResolveError):
        load_yaml("s: &sc hello\nm:\n  <<: *sc\n")
