"""Deterministic topological sort, cycle extraction, and DAG critical-path planner."""

from __future__ import annotations

import heapq
from dataclasses import dataclass

from dagkit.graph import DirectedGraph


class CycleError(ValueError):
    """Raised when a topological or critical-path operation encounters a cycle."""

    def __init__(self, message: str, cycle: list[str] | None = None) -> None:
        super().__init__(message)
        self.cycle = cycle or []


@dataclass(frozen=True)
class NodeSchedule:
    node_id: str
    duration: float
    earliest_start: float
    earliest_finish: float
    latest_start: float
    latest_finish: float
    slack: float


@dataclass(frozen=True)
class CriticalPathResult:
    order: list[str]
    total_duration: float
    critical_nodes: list[str]
    critical_path: list[str]
    schedules: dict[str, NodeSchedule]


def find_cycle(graph: DirectedGraph) -> list[str] | None:
    """Return a directed cycle path `[v0, ..., v0]` if one exists, otherwise None."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    parent: dict[str, str | None] = {}

    def dfs(u: str) -> list[str] | None:
        state[u] = 1
        for v, _w in graph.neighbors(u):
            if v == u:
                continue
            st = state.get(v, 0)
            if st == 1:
                cycle = [v, u]
                cur = parent.get(u)
                while cur is not None and cur != v:
                    cycle.append(cur)
                    cur = parent.get(cur)
                cycle.append(v)
                cycle.reverse()
                return cycle
            if st == 0:
                parent[v] = u
                found = dfs(v)
                if found is not None:
                    return found
        state[u] = 2
        return None

    for node in graph.nodes():
        if state.get(node, 0) == 0:
            parent[node] = None
            cyc = dfs(node)
            if cyc is not None:
                return cyc
    return None


def topological_sort(graph: DirectedGraph) -> list[str]:
    """Lexicographically smallest topological ordering via Kahn's algorithm."""
    in_deg = {n: graph.in_degree(n) for n in graph.nodes()}
    heap = [n for n, d in in_deg.items() if d == 0]
    heapq.heapify(heap)

    order: list[str] = []
    while heap:
        u = heapq.heappop(heap)
        order.append(u)
        for v, _w in graph.neighbors(u):
            in_deg[v] -= 1
            if in_deg[v] == 0:
                heapq.heappush(heap, v)

    if len(order) != len(in_deg):
        cycle = find_cycle(graph)
        raise CycleError(f"Graph contains a cycle: {cycle}", cycle=cycle)
    return order


def critical_path(graph: DirectedGraph) -> CriticalPathResult:
    """Compute earliest/latest start, slack, and critical path in a weighted DAG."""
    order = topological_sort(graph)
    if not order:
        return CriticalPathResult(
            order=[],
            total_duration=0.0,
            critical_nodes=[],
            critical_path=[],
            schedules={},
        )

    es: dict[str, float] = {n: 0.0 for n in order}
    ef: dict[str, float] = {}
    pred_best: dict[str, str | None] = {n: None for n in order}

    for u in order:
        dur = graph.node_duration(u)
        ef[u] = es[u] + dur
        for v, w in graph.neighbors(u):
            cand = ef[u] + w
            if cand > es[v]:
                es[v] = cand
                pred_best[v] = u

    total_duration = max(ef.values())

    lf: dict[str, float] = {n: total_duration for n in order}
    ls: dict[str, float] = {}
    for u in reversed(order):
        succs = graph.neighbors(u)
        if succs:
            lf[u] = min(ls[v] - w for v, w in succs)
        ls[u] = lf[u] - graph.node_duration(u)

    schedules: dict[str, NodeSchedule] = {}
    critical_nodes: list[str] = []
    for n in order:
        slack = round(ls[n] - es[n], 9)
        if abs(slack) < 1e-9:
            slack = 0.0
            critical_nodes.append(n)
        schedules[n] = NodeSchedule(
            node_id=n,
            duration=graph.node_duration(n),
            earliest_start=es[n],
            earliest_finish=ef[n],
            latest_start=ls[n],
            latest_finish=lf[n],
            slack=slack,
        )

    # Reconstruct one longest path ending at a node achieving total_duration
    end_node = next(n for n in order if abs(ef[n] - total_duration) < 1e-9)
    path: list[str] = []
    cur: str | None = end_node
    while cur is not None:
        path.append(cur)
        cur = pred_best[cur]
    path.reverse()

    return CriticalPathResult(
        order=order,
        total_duration=total_duration,
        critical_nodes=critical_nodes,
        critical_path=path,
        schedules=schedules,
    )
