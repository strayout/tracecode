"""Task execution runner with retries and downstream failure skipping."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .graph import DAG
from .scheduler import Scheduler


@dataclass(frozen=True)
class TaskOutcome:
    """Execution record for a single task."""

    task_id: str
    status: str  # "SUCCESS", "FAILED", "SKIPPED"
    attempts: int
    result: Any = None
    error: str | None = None


@dataclass
class RunReport:
    """Aggregated outcomes from executing a DAG."""

    outcomes: dict[str, TaskOutcome] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return all(o.status == "SUCCESS" for o in self.outcomes.values())


class TaskRunner:
    """Executes DAG tasks sequentially using Scheduler.execution_order()."""

    def __init__(self, dag: DAG) -> None:
        self.dag = dag
        self.scheduler = Scheduler(dag)

    def run(self, handlers: Mapping[str, Callable[[], Any]]) -> RunReport:
        plan = self.scheduler.execution_order()
        report = RunReport()
        failed_or_skipped: set[str] = set()

        for tid in plan:
            deps = self.dag.dependencies_of(tid)
            if deps & failed_or_skipped:
                report.outcomes[tid] = TaskOutcome(
                    task_id=tid,
                    status="SKIPPED",
                    attempts=0,
                    error="upstream failure",
                )
                failed_or_skipped.add(tid)
                continue

            spec = self.dag.get_task(tid)
            fn = handlers[tid]
            max_attempts = max(1, spec.retries + 1)
            attempts = 0
            last_error: str | None = None
            while attempts < max_attempts:
                attempts += 1
                try:
                    value = fn()
                    report.outcomes[tid] = TaskOutcome(
                        task_id=tid,
                        status="SUCCESS",
                        attempts=attempts,
                        result=value,
                    )
                    report.order.append(tid)
                    last_error = None
                    break
                except Exception as exc:
                    last_error = str(exc)

            if last_error is not None:
                report.outcomes[tid] = TaskOutcome(
                    task_id=tid,
                    status="FAILED",
                    attempts=attempts,
                    error=last_error,
                )
                failed_or_skipped.add(tid)

        return report
