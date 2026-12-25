"""DAG model, edge management, and cycle detection."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from .errors import CycleError, DuplicateTaskError, TaskNotFoundError


@dataclass(frozen=True)
class TaskSpec:
    """Declarative metadata for a schedulable DAG task."""

    task_id: str
    priority: int = 0
    retries: int = 0
    dependencies: tuple[str, ...] = field(default_factory=tuple)


class DAG:
    """Directed acyclic graph of tasks and prerequisite dependencies."""

    def __init__(self) -> None:
        self._tasks: dict[str, TaskSpec] = {}
        self._dependents: dict[str, set[str]] = {}
        self._dependencies: dict[str, set[str]] = {}

    def add_task(
        self,
        task_id: str,
        *,
        priority: int = 0,
        retries: int = 0,
        depends_on: Iterable[str] = (),
    ) -> TaskSpec:
        if task_id in self._tasks:
            raise DuplicateTaskError(f"Task already exists: {task_id!r}")
        deps = tuple(depends_on)
        spec = TaskSpec(task_id=task_id, priority=priority, retries=retries, dependencies=deps)
        self._tasks[task_id] = spec
        self._dependencies[task_id] = set()
        self._dependents.setdefault(task_id, set())
        for dep in deps:
            self.add_dependency(task_id, dep)
        return spec

    def add_dependency(self, task_id: str, upstream_id: str) -> None:
        if task_id not in self._tasks:
            raise TaskNotFoundError(f"Unknown task: {task_id!r}")
        if upstream_id not in self._tasks:
            raise TaskNotFoundError(f"Unknown upstream task: {upstream_id!r}")
        self._dependencies[task_id].add(upstream_id)
        self._dependents[upstream_id].add(task_id)

    def get_task(self, task_id: str) -> TaskSpec:
        if task_id not in self._tasks:
            raise TaskNotFoundError(f"Unknown task: {task_id!r}")
        return self._tasks[task_id]

    def task_ids(self) -> list[str]:
        return sorted(self._tasks)

    def dependencies_of(self, task_id: str) -> set[str]:
        if task_id not in self._tasks:
            raise TaskNotFoundError(f"Unknown task: {task_id!r}")
        return set(self._dependencies[task_id])

    def dependents_of(self, task_id: str) -> set[str]:
        if task_id not in self._tasks:
            raise TaskNotFoundError(f"Unknown task: {task_id!r}")
        return set(self._dependents[task_id])

    def detect_cycle(self) -> Optional[list[str]]:
        """Return a cycle path list if the graph contains a cycle, else None."""
        visited: set[str] = set()
        stack: list[str] = []

        def _dfs(node: str) -> Optional[list[str]]:
            visited.add(node)
            stack.append(node)
            for nxt in sorted(self._dependents[node]):
                if nxt in visited:
                    if nxt in stack:
                        idx = stack.index(nxt)
                        return stack[idx:] + [nxt]
                    return [nxt, node, nxt]
                found = _dfs(nxt)
                if found is not None:
                    return found
            stack.pop()
            return None

        for node in sorted(self._tasks):
            if node not in visited:
                cycle = _dfs(node)
                if cycle is not None:
                    return cycle
        return None

    def validate(self) -> None:
        """Raise CycleError if the DAG contains any dependency cycle."""
        cycle = self.detect_cycle()
        if cycle is not None:
            raise CycleError(cycle)

    def in_degrees(self) -> dict[str, int]:
        return {tid: len(self._dependencies[tid]) for tid in self._tasks}
