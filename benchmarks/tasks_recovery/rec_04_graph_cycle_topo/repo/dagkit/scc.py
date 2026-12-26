"""Tarjan's strongly connected components algorithm and condensation DAG builder."""

from __future__ import annotations

from dagkit.graph import DirectedGraph


def tarjan_scc(graph: DirectedGraph) -> list[list[str]]:
    """Compute strongly connected components sorted deterministically."""
    index_counter = 0
    index_map: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index_counter
        index_map[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)

        for w, _weight in graph.neighbors(v):
            if w not in index_map:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            else:
                lowlink[v] = min(lowlink[v], index_map[w])

        if lowlink[v] == index_map[v]:
            comp: list[str] = []
            while True:
                member = stack.pop()
                on_stack.discard(member)
                comp.append(member)
                if member == v:
                    break
            comp.sort()
            components.append(comp)

    for node in graph.nodes():
        if node not in index_map:
            strongconnect(node)

    components.sort(key=lambda c: c[0])
    return components


def condensation_dag(graph: DirectedGraph) -> tuple[DirectedGraph, dict[str, int]]:
    """Build the DAG of strongly connected components and return (dag, node->comp_idx)."""
    sccs = tarjan_scc(graph)
    node_to_comp: dict[str, int] = {}
    dag = DirectedGraph()
    for idx, comp in enumerate(sccs):
        comp_id = f"scc_{idx}"
        dag.add_node(comp_id)
        for member in comp:
            node_to_comp[member] = idx

    for edge in graph.edges():
        cu = node_to_comp[edge.source]
        cv = node_to_comp[edge.target]
        if cu != cv:
            dag.add_edge(f"scc_{cu}", f"scc_{cv}", weight=edge.weight)

    return dag, node_to_comp
