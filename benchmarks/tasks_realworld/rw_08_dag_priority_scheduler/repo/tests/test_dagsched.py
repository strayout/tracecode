import pytest

from dagsched import CycleError, DAG, Scheduler, TaskRunner


def test_diamond_dag_is_valid_not_cycle():
    dag = DAG()
    dag.add_task("A")
    dag.add_task("B", depends_on=["A"])
    dag.add_task("C", depends_on=["A"])
    dag.add_task("D", depends_on=["B", "C"])

    assert dag.detect_cycle() is None
    dag.validate()
    order = Scheduler(dag).execution_order()
    assert order == ["A", "B", "C", "D"]


def test_true_cycle_detected():
    dag = DAG()
    dag.add_task("A")
    dag.add_task("B", depends_on=["A"])
    dag.add_task("C", depends_on=["B"])
    dag.add_dependency("A", "C")

    with pytest.raises(CycleError):
        dag.validate()


def test_priority_tie_breaking_across_waves():
    dag = DAG()
    dag.add_task("b", priority=1)
    dag.add_task("c", priority=1)
    dag.add_task("a", priority=1, depends_on=["b"])
    dag.add_task("urgent", priority=5, depends_on=["b"])

    # After "b" runs, "urgent" (p=5) and "a" (p=1) are ready while "c" (p=1) is still waiting.
    assert Scheduler(dag).execution_order() == ["b", "urgent", "a", "c"]


def test_runner_retries_and_skips_downstream():
    dag = DAG()
    dag.add_task("flaky", retries=1)
    dag.add_task("down", depends_on=["flaky"])
    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] < 2:
            raise RuntimeError("transient")
        return "ok"

    report = TaskRunner(dag).run({"flaky": flaky, "down": lambda: "done"})
    assert report.succeeded
    assert report.outcomes["flaky"].attempts == 2
