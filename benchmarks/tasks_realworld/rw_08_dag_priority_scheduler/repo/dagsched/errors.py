"""Exception classes for dagsched."""


class DagSchedError(Exception):
    """Base error for DAG construction and scheduling."""


class DuplicateTaskError(DagSchedError):
    """Raised when adding a task ID that already exists in the DAG."""


class TaskNotFoundError(DagSchedError):
    """Raised when referencing a task ID that is not registered."""


class CycleError(DagSchedError):
    """Raised when a cycle is detected in the task dependency graph."""

    def __init__(self, cycle_path: list[str] | None = None):
        self.cycle_path = cycle_path or []
        detail = " -> ".join(self.cycle_path) if self.cycle_path else "cycle detected"
        super().__init__(f"Dependency cycle detected: {detail}")
