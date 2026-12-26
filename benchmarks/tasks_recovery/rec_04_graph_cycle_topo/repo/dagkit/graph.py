"""Weighted directed graph data structure with node durations and edge queries."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    weight: float = 0.0


class DirectedGraph:
    """Weighted directed graph supporting parallel-edge max consolidation."""

    def __init__(self) -> None:
        self._nodes: dict[str, float] = {}
        self._adj: dict[str, dict[str, float]] = {}
        self._rev: dict[str, dict[str, float]] = {}
        self._in_degree: dict[str, int] = {}

    def add_node(self, node_id: str, *, duration: float = 0.0) -> None:
        if duration < 0:
            raise ValueError(f"Node duration must be non-negative: {duration}")
        if node_id not in self._nodes:
            self._nodes[node_id] = float(duration)
            self._adj[node_id] = {}
            self._rev[node_id] = {}
            self._in_degree[node_id] = 0
        elif duration > 0.0 or self._nodes[node_id] == 0.0:
            self._nodes[node_id] = float(duration)

    def add_edge(self, source: str, target: str, weight: float = 0.0) -> None:
        if weight < 0:
            raise ValueError(f"Edge weight must be non-negative: {weight}")
        if source not in self._nodes:
            self.add_node(source)
        if target not in self._nodes:
            self.add_node(target)

        self._adj[source][target] = float(weight)
        self._rev[target][source] = float(weight)
        self._in_degree[target] += 1

    def remove_edge(self, source: str, target: str) -> bool:
        if source in self._adj and target in self._adj[source]:
            del self._adj[source][target]
            del self._rev[target][source]
            self._in_degree[target] = max(0, self._in_degree[target] - 1)
            return True
        return False

    def nodes(self) -> list[str]:
        return sorted(self._nodes.keys())

    def node_duration(self, node_id: str) -> float:
        return self._nodes[node_id]

    def neighbors(self, node_id: str) -> list[tuple[str, float]]:
        return sorted(self._adj.get(node_id, {}).items())

    def predecessors(self, node_id: str) -> list[tuple[str, float]]:
        return sorted(self._rev.get(node_id, {}).items())

    def in_degree(self, node_id: str) -> int:
        return self._in_degree[node_id]

    def out_degree(self, node_id: str) -> int:
        return len(self._adj.get(node_id, {}))

    def has_edge(self, source: str, target: str) -> bool:
        return target in self._adj.get(source, {})

    def edge_weight(self, source: str, target: str) -> float:
        return self._adj[source][target]

    def edges(self) -> list[Edge]:
        out: list[Edge] = []
        for u in sorted(self._adj):
            for v, w in sorted(self._adj[u].items()):
                out.append(Edge(source=u, target=v, weight=w))
        return out
