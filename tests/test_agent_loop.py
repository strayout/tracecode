from __future__ import annotations

from pathlib import Path

from tracecode.eval.harness import load_task
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import ApprovalDecision, RunStatus, TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.store import TraceStore
from tracecode.sandbox.local_temp import LocalTempSandbox

TASK1_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "tasks" / "task_01_interval_scheduler"


def test_self_repair_loop_and_persistence(tmp_path: Path):
    task = load_task(TASK1_DIR)
    llm = MockLLMClient(
        responses=[
            LLMResponse(
                text="Read intervals.py",
                tool_calls=[ToolCall(id="c1", name="read_file", arguments={"path": "scheduler/intervals.py"})],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            ),
            # Deliberately wrong edit first (still fails test!)
            LLMResponse(
                text="Try wrong edit",
                tool_calls=[
                    ToolCall(
                        id="c2",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "    return a_start <= b_end and b_start <= a_end",
                            "new_text": "    return a_start < b_end and b_start <= a_end",
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=120, completion_tokens=30, total_tokens=150),
            ),
            LLMResponse(
                text="Verify with tests",
                tool_calls=[ToolCall(id="c3", name="run_tests", arguments={})],
                usage=TokenUsage(prompt_tokens=140, completion_tokens=15, total_tokens=155),
            ),
            # Observe failure and fix second side too
            LLMResponse(
                text="Fix remaining <= to <",
                tool_calls=[
                    ToolCall(
                        id="c4",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "    return a_start < b_end and b_start <= a_end",
                            "new_text": "    return a_start < b_end and b_start < a_end",
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=160, completion_tokens=30, total_tokens=190),
            ),
            LLMResponse(
                text="Re-run tests",
                tool_calls=[ToolCall(id="c5", name="run_tests", arguments={})],
                usage=TokenUsage(prompt_tokens=180, completion_tokens=15, total_tokens=195),
            ),
            LLMResponse(
                text="Both endpoints now use strict < comparison and all visible tests pass.",
                tool_calls=[],
                usage=TokenUsage(prompt_tokens=200, completion_tokens=20, total_tokens=220),
            ),
        ]
    )

    events: list[str] = []
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "loop-repair-1")
        rt = AgentRuntime(llm, max_steps=10, max_tokens=20000)
        trace = rt.run(
            task,
            sb,
            mode="text",
            run_id="loop-repair-1",
            event_callback=lambda e: events.append(e["type"]),
        )
    finally:
        sb.cleanup()

    assert trace.status == RunStatus.COMPLETED
    assert trace.stop_reason == "model_finished"
    assert len(trace.steps) == 6
    assert trace.steps[2].tool_results[0].ok is True
    assert "EXIT=1" in trace.steps[2].tool_results[0].output  # caught real failure!
    assert "EXIT=0" in trace.steps[4].tool_results[0].output  # repaired!
    assert "run_started" in events and "run_finished" in events
    assert "scheduler/intervals.py" in trace.modified_files

    store = TraceStore(tmp_path / "tracecode.db", tmp_path / "runs")
    json_path = store.save_trace(trace)
    assert json_path.is_file()
    row = store.load_run_row("loop-repair-1")
    assert row is not None and row["total_tokens"] == 1030
    assert len(store.load_steps("loop-repair-1")) == 6


def test_repeat_loop_and_budget_and_hitl_breakers():
    task = load_task(TASK1_DIR)

    # Repeat loop breaker
    repeat_llm = MockLLMClient(
        responses=[
            LLMResponse(tool_calls=[ToolCall(id=f"r{i}", name="list_files", arguments={})])
            for i in range(5)
        ]
    )
    sb1 = LocalTempSandbox()
    try:
        sb1.prepare_workspace(task.repo_dir, "loop-repeat")
        t1 = AgentRuntime(repeat_llm, max_steps=8).run(task, sb1)
    finally:
        sb1.cleanup()
    assert t1.status == RunStatus.FAILED
    assert t1.stop_reason == "repeat_loop_detected"
    assert len(t1.steps) == 3
    assert t1.steps[1].guardrail_event == "repeat_warning"
    assert t1.steps[2].guardrail_event == "repeat_loop_detected"

    # Max steps breaker
    max_llm = MockLLMClient(
        responses=[
            LLMResponse(tool_calls=[ToolCall(id=f"m{i}", name="list_files", arguments={"path": "." if i % 2 == 0 else "scheduler"})])
            for i in range(5)
        ]
    )
    sb2 = LocalTempSandbox()
    try:
        sb2.prepare_workspace(task.repo_dir, "loop-maxsteps")
        t2 = AgentRuntime(max_llm, max_steps=2).run(task, sb2)
    finally:
        sb2.cleanup()
    assert t2.status == RunStatus.FAILED
    assert t2.stop_reason == "max_steps_reached"
    assert len(t2.steps) == 2

    # Token budget breaker
    tok_llm = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[ToolCall(id="t1", name="list_files", arguments={})],
                usage=TokenUsage(prompt_tokens=900, completion_tokens=200, total_tokens=1100),
            )
        ]
    )
    sb3 = LocalTempSandbox()
    try:
        sb3.prepare_workspace(task.repo_dir, "loop-tokens")
        t3 = AgentRuntime(tok_llm, max_steps=5, max_tokens=1000).run(task, sb3)
    finally:
        sb3.cleanup()
    assert t3.status == RunStatus.FAILED
    assert t3.stop_reason == "token_budget_exceeded"

    # HITL approval reject + abort
    hitl_llm = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="h1",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "return a_start <= b_end and b_start <= a_end",
                            "new_text": "return a_start < b_end and b_start < a_end",
                        },
                    )
                ]
            )
        ]
    )
    sb4 = LocalTempSandbox()
    try:
        sb4.prepare_workspace(task.repo_dir, "loop-hitl")
        t4 = AgentRuntime(hitl_llm, max_steps=5).run(
            task,
            sb4,
            approval_callback=lambda _req: ApprovalDecision(approved=False, note="Not safe", abort_run=True),
        )
    finally:
        sb4.cleanup()
    assert t4.status == RunStatus.ABORTED
    assert t4.stop_reason == "approval_aborted"
    assert t4.modified_files == []
