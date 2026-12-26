"""Hidden regression and edge-case tests for dagkit."""

import pytest

from dagkit import (
    CycleError,
    DirectedGraph,
    condensation_dag,
    critical_path,
    find_cycle,
    tarjan_scc,
    topological_sort,
)


def test_tarjan_scc_complex_cross_edges_between_cycles():
    # SCC1: {a, b} (a <-> b)
    # SCC2: {c, d} (c <-> d)
    # SCC3: {e} (singleton)
    # Cross edges: e -> a, e -> c, c -> a (no edge from {a,b} back to {c,d} or {e})
    g = DirectedGraph()
    for u, v in [
        ("a", "b"),
        ("b", "a"),
        ("c", "d"),
        ("d", "c"),
        ("c", "a"),
        ("e", "a"),
        ("e", "c"),
    ]:
        g.add_edge(u, v)

    assert tarjan_scc(g) == [["a", "b"], ["c", "d"], ["e"]]
    cdag, mapping = condensation_dag(g)
    assert len(cdag.nodes()) == 3
    order = topological_sort(cdag)
    assert order[0] == f"scc_{mapping['e']}"
    assert order[-1] == f"scc_{mapping['a']}"


def test_duplicate_edges_increasing_and_decreasing_weights_and_removal():
    g = DirectedGraph()
    g.add_node("s", duration=1.0)
    g.add_node("m1", duration=2.0)
    g.add_node("m2", duration=4.0)
    g.add_node("t", duration=1.0)

    g.add_edge("s", "m1", weight=3.0)
    g.add_edge("s", "m1", weight=9.0)
    g.add_edge("s", "m1", weight=5.0)
    g.add_edge("m1", "t", weight=2.0)
    g.add_edge("s", "m2", weight=1.0)
    g.add_edge("m2", "t", weight=1.0)

    assert g.edge_weight("s", "m1") == 9.0
    assert g.in_degree("m1") == 1

    cp = critical_path(g)
    # Path s -> m1 -> t: 1 + 9 + 2 + 2 + 1 = 15.0
    # Path s -> m2 -> t: 1 + 1 + 4 + 1 + 1 = 8.0
    assert cp.total_duration == 15.0
    assert cp.critical_path == ["s", "m1", "t"]
    assert cp.schedules["m1"].slack == 0.0
    assert cp.schedules["m2"].slack == 7.0

    assert g.remove_edge("s", "m1") is True
    assert g.in_degree("m1") == 0


def test_self_loop_on_isolated_node_and_multi_node_cycle():
    g1 = DirectedGraph()
    g1.add_edge("solo", "solo")
    assert find_cycle(g1) == ["solo", "solo"]
    with pytest.raises(CycleError):
        critical_path(g1)

    g2 = DirectedGraph()
    for u, v in [("x", "y"), ("y", "z"), ("z", "x"), ("w", "x")]:
        g2.add_edge(u, v)
    cyc = find_cycle(g2)
    assert cyc is not None
    assert cyc[0] == cyc[-1]
    assert set(cyc[:-1]) == {"x", "y", "z"}
