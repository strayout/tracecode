import pytest

from dagsched import CycleError, DAG, DuplicateTaskError, Scheduler, TaskNotFoundError, TaskRunner


def test_complex_multi_diamond_dag_no_false_positive():
    dag = DAG()
    for tid in ("root", "b1", "b2", "b3", "m1", "m2", "sink"):
        dag.add_task(tid)
    dag.add_dependency("b1", "root")
    dag.add_dependency("b2", "root")
    dag.add_dependency("b3", "root")
    dag.add_dependency("m1", "b1")
    dag.add_dependency("m1", "b2")
    dag.add_dependency("m2", "b2")
    dag.add_dependency("m2", "b3")
    dag.add_dependency("sink", "m1")
    dag.add_dependency("sink", "m2")

    assert dag.detect_cycle() is None
    order = Scheduler(dag).execution_order()
    assert order[0] == "root"
    assert order[-1] == "sink"
    assert len(order) == 7


def test_self_loop_and_partial_cycle_detected():
    dag_self = DAG()
    dag_self.add_task("x")
    dag_self.add_dependency("x", "x")
    assert dag_self.detect_cycle() is not None
    with pytest.raises(CycleError):
        Scheduler(dag_self).execution_order()

    dag_mix = DAG()
    dag_mix.add_task("ok1")
    dag_mix.add_task("ok2", depends_on=["ok1"])
    dag_mix.add_task("c1")
    dag_mix.add_task("c2", depends_on=["c1"])
    dag_mix.add_dependency("c1", "c2")
    cycle = dag_mix.detect_cycle()
    assert cycle is not None and set(cycle) <= {"c1", "c2"}


def test_global_priority_and_lex_tiebreak_across_multiple_waves():
    dag = DAG()
    dag.add_task("n1", priority=10)
    dag.add_task("n3", priority=10)
    dag.add_task("n0", priority=10, depends_on=["n1"])
    dag.add_task("n2", priority=10, depends_on=["n0"])
    dag.add_task("hi", priority=100, depends_on=["n2"])
    dag.add_task("z", priority=0)

    # Ready initially: n1(10), n3(10), z(0) -> run n1
    # Ready: n0(10), n3(10), z(0) -> run n0
    # Ready: n2(10), n3(10), z(0) -> run n2
    # Ready: hi(100), n3(10), z(0) -> run hi
    # Ready: n3(10), z(0) -> run n3, then z
    assert Scheduler(dag).execution_order() == ["n1", "n0", "n2", "hi", "n3", "z"]


def test_waves_diamond_dag():
    dag = DAG()
    dag.add_task("A")
    dag.add_task("B", depends_on=["A"])
    dag.add_task("C", depends_on=["A"])
    dag.add_task("D", depends_on=["B", "C"])

    assert Scheduler(dag).execution_waves() == [["A"], ["B", "C"], ["D"]]


def test_runner_failure_propagates_skip():
    dag = DAG()
    dag.add_task("a", retries=1)
    dag.add_task("b", depends_on=["a"])
    dag.add_task("c")

    def fail():
        raise RuntimeError("boom")

    report = TaskRunner(dag).run({"a": fail, "b": lambda: "never", "c": lambda: "ok"})
    assert not report.succeeded
    assert report.outcomes["a"].status == "FAILED"
    assert report.outcomes["a"].attempts == 2
    assert report.outcomes["b"].status == "SKIPPED"
    assert report.outcomes["c"].status == "SUCCESS"


def test_errors_duplicate_and_missing():
    dag = DAG()
    dag.add_task("a")
    with pytest.raises(DuplicateTaskError):
        dag.add_task("a")
    with pytest.raises(TaskNotFoundError):
        dag.add_dependency("a", "missing")
