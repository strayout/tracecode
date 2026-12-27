from __future__ import annotations

from unittest.mock import Mock

import pytest

from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import CompactionEvent, RunStatus, TaskSpec, TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.sandbox.base import SandboxBackend
from tracecode.tools.registry import ToolRegistry


@pytest.fixture
def task():
    return TaskSpec(task_id="budget", title="Check", description="Inspect app.py", repo_dir=".", hidden_tests_dir="")


@pytest.fixture
def sandbox():
    box = Mock(spec=SandboxBackend, isolation_mode="test")
    box.git_diff.return_value = ""
    box.modified_files.return_value = []
    return box


def _runtime(tmp_path, llm, **options):
    return AgentRuntime(
        llm, max_steps=3, max_tokens=100, artifacts_dir=tmp_path / "artifacts",
        transcripts_dir=tmp_path / "transcripts", **options,
    )


def _assert_budget_stop(trace):
    assert trace.status == RunStatus.FAILED
    assert trace.stop_reason == "token_budget_exceeded", trace.error
    assert trace.total_usage.total_tokens == 100
    assert not trace.final_summary


def test_prepare_charges_usage_without_compaction_event(tmp_path, task, sandbox, monkeypatch):
    llm = MockLLMClient(responses=[])
    runtime = _runtime(tmp_path, llm)

    def prepare(run_id, step_index, messages, *args, **kwargs):
        return messages, [], TokenUsage(total_tokens=100)

    monkeypatch.setattr(runtime.compactor, "prepare", prepare)
    trace = runtime.run(task, sandbox)
    assert llm.call_count == 0
    assert trace.compaction_count == 0
    _assert_budget_stop(trace)


@pytest.mark.parametrize("with_event", [False, True])
def test_reactive_compaction_at_limit_prevents_retry(tmp_path, task, sandbox, monkeypatch, with_event):
    def overflow(messages, tools, turn):
        raise RuntimeError("context_length_exceeded")

    llm = MockLLMClient(policy=overflow)
    runtime = _runtime(tmp_path, llm)

    def compact(run_id, step_index, messages, *args, **kwargs):
        event = CompactionEvent(level="L4_reactive", chars_before=8000, chars_after=2000)
        return messages, event if with_event else None, TokenUsage(total_tokens=100)

    monkeypatch.setattr(runtime.compactor, "reactive_compact", compact)
    trace = runtime.run(task, sandbox)
    assert llm.call_count == 1
    _assert_budget_stop(trace)


def test_successful_goal_judge_cannot_accept_final_answer_at_limit(tmp_path, task, sandbox):
    llm = MockLLMClient(
        responses=[LLMResponse(text="Done.", usage=TokenUsage(total_tokens=40))],
        summary_text='{"ok":true,"impossible":false,"reason":"verified"}',
    )
    trace = _runtime(tmp_path, llm, goal_judge=True).run(task, sandbox)
    assert llm.call_count == llm.summarize_calls == 1
    assert trace.goal_judge_events[0]["ok"] is True
    assert trace.goal_judge_events[0]["tokens"] == 60
    _assert_budget_stop(trace)


def test_subagent_exhaustion_stops_dispatch_and_pairs_remaining_calls(tmp_path, task, sandbox, monkeypatch):
    requested = [
        ToolCall(id="explore", name="explore_codebase", arguments={"query": "Locate app.py"}),
        ToolCall(id="list", name="list_files", arguments={}),
        ToolCall(id="read", name="read_file", arguments={"path": "app.py"}),
        ToolCall(id="edit", name="write_file", arguments={"path": "note.txt", "content": "unexpected"}),
    ]
    llm = MockLLMClient(responses=[
        LLMResponse(tool_calls=requested, usage=TokenUsage(total_tokens=25)),
        LLMResponse(text="Found app.py.", usage=TokenUsage(total_tokens=75)),
    ])
    dispatched = []
    execute = ToolRegistry.execute_with_events

    def record(registry, call):
        dispatched.append(call.id)
        return execute(registry, call)

    monkeypatch.setattr(ToolRegistry, "execute_with_events", record)
    checkpoints = []
    trace = _runtime(tmp_path, llm).run(task, sandbox, mode="explore", checkpoint_callback=checkpoints.append)
    assert dispatched == ["explore"]
    assert llm.call_count == 2
    _assert_budget_stop(trace)
    [step] = trace.steps
    ids = [call.id for call in requested]
    assert [result.tool_call_id for result in step.tool_results] == ids
    assert all(not result.ok and "token_budget_exceeded" in (result.error or "")
               for result in step.tool_results[1:])
    [checkpoint] = checkpoints
    assert checkpoint["total_usage"]["total_tokens"] == 100
    responses = [message for message in checkpoint["messages"] if message["role"] == "tool"]
    assert [message["tool_call_id"] for message in responses] == ids
    assert all("token_budget_exceeded" in message["content"] for message in responses[1:])


def test_subagent_respects_remaining_budget_below_one_thousand(tmp_path, task, sandbox):
    # Only 75 tokens remain. Spending them on a tool request must stop the inner
    # runtime before it executes that tool or requests another model response.
    llm = MockLLMClient(responses=[
        LLMResponse(
            usage=TokenUsage(total_tokens=25),
            tool_calls=[ToolCall(id="explore", name="explore_codebase", arguments={"query": "Find app.py"})],
        ),
        LLMResponse(
            usage=TokenUsage(total_tokens=75),
            tool_calls=[ToolCall(id="inner", name="list_files", arguments={})],
        ),
        LLMResponse(text="Unexpected extra model turn", usage=TokenUsage(total_tokens=1)),
    ])
    trace = _runtime(tmp_path, llm).run(task, sandbox, mode="explore")
    sandbox.list_files.assert_not_called()
    assert llm.call_count == 2
    _assert_budget_stop(trace)
