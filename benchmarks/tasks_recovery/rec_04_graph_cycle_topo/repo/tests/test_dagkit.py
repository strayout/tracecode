"""Visible tests for dagkit weighted graph algorithms."""

import pytest

from dagkit import (
    CycleError,
    DirectedGraph,
    critical_path,
    find_cycle,
    tarjan_scc,
    topological_sort,
)


def test_duplicate_parallel_edges_keep_max_weight_and_valid_in_degree():
    g = DirectedGraph()
    g.add_node("A", duration=2.0)
    g.add_node("B", duration=3.0)
    g.add_edge("A", "B", weight=10.0)
    g.add_edge("A", "B", weight=4.0)  # Duplicate parallel edge with smaller weight

    assert g.edge_weight("A", "B") == 10.0
    assert g.in_degree("B") == 1
    assert topological_sort(g) == ["A", "B"]
    cp = critical_path(g)
    assert cp.total_duration == 15.0
    assert cp.critical_path == ["A", "B"]


def test_tarjan_scc_does_not_merge_cross_edges():
    # Diamond DAG: A -> B, A -> C, B -> D, C -> D
    # Every node is its own singleton SCC!
    g = DirectedGraph()
    for u, v in [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")]:
        g.add_edge(u, v)

    sccs = tarjan_scc(g)
    assert sccs == [["A"], ["B"], ["C"], ["D"]]


def test_self_loop_detected_by_find_cycle_and_topo():
    g = DirectedGraph()
    g.add_edge("A", "B")
    g.add_edge("B", "B")

    cyc = find_cycle(g)
    assert cyc == ["B", "B"]
    with pytest.raises(CycleError) as exc_info:
        topological_sort(g)
    assert exc_info.value.cycle == ["B", "B"]
