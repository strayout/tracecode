"""Directed acyclic graph for RBAC role inheritance."""

from __future__ import annotations

from collections import deque


class CycleDetectedError(ValueError):
    """Raised when adding an inheritance edge would introduce a cycle."""


class RoleGraph:
    """Tracks child -> parent role inheritance edges with cycle checks."""

    def __init__(self) -> None:
        self._parents: dict[str, set[str]] = {}
        self._children: dict[str, set[str]] = {}

    def ensure_node(self, role_id: str) -> None:
        self._parents.setdefault(role_id, set())
        self._children.setdefault(role_id, set())

    def add_inheritance(self, child_role: str, parent_role: str) -> None:
        """Declare that `child_role` inherits all rules from `parent_role`."""
        if child_role == parent_role:
            raise CycleDetectedError(f"Role {child_role!r} cannot inherit from itself")
        self.ensure_node(child_role)
        self.ensure_node(parent_role)
        if child_role in self.ancestors(parent_role):
            raise CycleDetectedError(
                f"Adding inheritance {child_role!r} -> {parent_role!r} creates a cycle"
            )
        self._parents[child_role].add(parent_role)
        self._children[parent_role].add(child_role)

    def remove_inheritance(self, child_role: str, parent_role: str) -> None:
        if child_role in self._parents:
            self._parents[child_role].discard(parent_role)
        if parent_role in self._children:
            self._children[parent_role].discard(child_role)

    def direct_parents(self, role_id: str) -> set[str]:
        return set(self._parents.get(role_id, set()))

    def direct_children(self, role_id: str) -> set[str]:
        return set(self._children.get(role_id, set()))

    def ancestors(self, role_id: str) -> list[str]:
        """Return transitively inherited ancestor roles in deterministic BFS order."""
        visited: set[str] = set()
        order: list[str] = []
        q: deque[str] = deque(sorted(self._parents.get(role_id, set())))
        while q:
            cur = q.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            order.append(cur)
            for nxt in sorted(self._parents.get(cur, set())):
                if nxt not in visited:
                    q.append(nxt)
        return order

    def descendants(self, role_id: str) -> set[str]:
        """Return all roles that directly or transitively inherit from `role_id`."""
        visited: set[str] = set()
        q: deque[str] = deque(self._children.get(role_id, set()))
        while q:
            cur = q.popleft()
            if cur in visited:
                continue
            visited.add(cur)
            for nxt in self._children.get(cur, set()):
                if nxt not in visited:
                    q.append(nxt)
        return visited

    def expand_roles(self, direct_roles: set[str]) -> list[str]:
        """Expand a set of direct roles into deduplicated effective roles (ancestors first)."""
        ordered: list[str] = []
        seen: set[str] = set()
        for role_id in sorted(direct_roles):
            for anc in reversed(self.ancestors(role_id)):
                if anc not in seen:
                    seen.add(anc)
                    ordered.append(anc)
            if role_id not in seen:
                seen.add(role_id)
                ordered.append(role_id)
        return ordered
