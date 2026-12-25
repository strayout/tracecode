"""Priority-based topological scheduler for DAG tasks."""

from __future__ import annotations

from collections import deque

from .errors import CycleError
from .graph import DAG


class Scheduler:
    """Computes execution order and waves respecting dependencies and priorities."""

    def __init__(self, dag: DAG) -> None:
        self.dag = dag

    def execution_order(self) -> list[str]:
        """Return task IDs ordered by dependencies, descending priority, then task_id."""
        self.dag.validate()
        indegree = self.dag.in_degrees()
        ready_initial = sorted(
            (tid for tid, deg in indegree.items() if deg == 0),
            key=lambda tid: (-self.dag.get_task(tid).priority, tid),
        )
        queue: deque[str] = deque(ready_initial)
        order: list[str] = []

        while queue:
            current = queue.popleft()
            order.append(current)
            newly_ready: list[str] = []
            for child in self.dag.dependents_of(current):
                indegree[child] -= 1
                if indegree[child] == 0:
                    newly_ready.append(child)
            newly_ready.sort(key=lambda tid: (-self.dag.get_task(tid).priority, tid))
            queue.extend(newly_ready)

        if len(order) != len(indegree):
            raise CycleError()
        return order

    def execution_waves(self) -> list[list[str]]:
        """Group tasks into parallelizable topological waves."""
        self.dag.validate()
        indegree = self.dag.in_degrees()
        current_wave = sorted(
            (tid for tid, deg in indegree.items() if deg == 0),
            key=lambda tid: (-self.dag.get_task(tid).priority, tid),
        )
        waves: list[list[str]] = []
        seen = 0

        while current_wave:
            waves.append(current_wave)
            seen += len(current_wave)
            next_wave: list[str] = []
            for tid in current_wave:
                for child in self.dag.dependents_of(tid):
                    indegree[child] -= 1
                    if indegree[child] == 0:
                        next_wave.append(child)
            current_wave = sorted(
                next_wave,
                key=lambda tid: (-self.dag.get_task(tid).priority, tid),
            )

        if seen != len(indegree):
            raise CycleError()
        return waves
