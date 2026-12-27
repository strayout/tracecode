from __future__ import annotations

from unittest.mock import Mock

import pytest

from tracecode.config import Settings, load_settings
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import RunStatus, TaskSpec, TokenUsage, ToolCall
from tracecode.runtime.budget import CallForecast, grace_allowance, request_size
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.router import EscalationTracker
from tracecode.sandbox.base import SandboxBackend
from tracecode.tools.pytest_scope import failure_digest
from tracecode.tools.registry import ToolDef, ToolRegistry


@pytest.fixture
def task():
    return TaskSpec(task_id="edge", title="Fix the parser", description="Fix parse()", repo_dir=".",
                    hidden_tests_dir="", visible_tests=["tests/test_parse.py"])


@pytest.fixture
def box():
    sandbox = Mock(spec=SandboxBackend, isolation_mode="mock")
    sandbox.git_diff.return_value = "diff --git a/parser.py b/parser.py\n-return False\n+return True"
    sandbox.modified_files.return_value = ["parser.py"]
    return sandbox


def registry(test_results, *, output_limit=6000):
    tools = ToolRegistry(max_output_chars=output_limit)
    tests = iter(test_results)
    tools.register(ToolDef(name="write_file", description="", parameters={}, handler=lambda _: "Saved"))
    tools.register(ToolDef(name="run_tests", description="", parameters={}, handler=lambda _: next(tests)))
    return tools


def request(name, index, tokens, *, target="tests/test_parse.py"):
    args = {"target": target} if name == "run_tests" else {"path": "parser.py", "content": "return True"}
    return LLMResponse(
        tool_calls=[ToolCall(id=f"t{index}", name=name, arguments=args)],
        usage=TokenUsage(prompt_tokens=tokens - 50, completion_tokens=50, total_tokens=tokens),
    )


def runtime(tmp_path, client, **kwargs):
    return AgentRuntime(client, artifacts_dir=tmp_path / "a", transcripts_dir=tmp_path / "t", **kwargs)


PASS = "[EXIT=0 | 42ms | isolation=mock]\n1 passed in 0.02s"
FAIL = ("[EXIT=1 | 42ms | isolation=mock]\n=== short test summary info ===\n"
        "FAILED tests/test_parse.py::test_one - AssertionError\n1 failed in 0.04s")


def test_defaults_and_overrides(tmp_path, monkeypatch):
    for k in ("TRACECODE_MAX_STEPS", "TRACECODE_MAX_TOKENS"):
        monkeypatch.delenv(k, raising=False)
    for cfg in (Settings(), load_settings(tmp_path / "missing"), runtime(tmp_path, MockLLMClient([]))):
        assert (cfg.max_steps, cfg.max_tokens) == (14, 96_000)
    monkeypatch.setenv("TRACECODE_MAX_STEPS", "12")
    monkeypatch.setenv("TRACECODE_MAX_TOKENS", "48000")
    cfg = load_settings(tmp_path / "missing")
    assert (cfg.max_steps, cfg.max_tokens) == (12, 48_000)


@pytest.mark.parametrize("mode,enabled,expected", [
    ("text", True, False), ("ast", False, False), ("ast", True, True),
])
def test_prompt_follows_tool_availability(tmp_path, task, box, mode, enabled, expected):
    client = MockLLMClient([LLMResponse(text="Done.")])
    runtime(tmp_path, client, enable_reference_tools=enabled).run(task, box, mode=mode)
    system = client.recorded_calls[0][0]["content"]
    assert ("find_references" in system) == ("repo_map" in system) == expected


def test_forecast_accounts_for_schema_and_stops_unaffordable_repeat(tmp_path, task, box):
    messages = [{"role": "user", "content": "查找引用"}]
    assert request_size(messages, [{"type": "function"}]) > request_size(messages, [])
    forecast = CallForecast()
    forecast.observe(200, TokenUsage(prompt_tokens=60, completion_tokens=15))
    assert forecast.estimate(400) == 135
    client = MockLLMClient([request("write_file", 1, 9000)])
    events = []
    trace = runtime(tmp_path, client, max_tokens=10000).run(task, box, registry=registry([]),
                                                          event_callback=events.append)
    assert trace.stop_reason == "token_budget_exceeded", trace.error
    assert client.call_count == 1 and trace.total_usage.total_tokens == 9000
    assert trace.steps[0].remaining_before_call == 10000 and trace.steps[0].predicted_tokens > 0
    assert any(e.get("blocked") and e["remaining_tokens"] == 1000 for e in events)


@pytest.mark.parametrize("final,success", [
    (LLMResponse(text="Fixed parse(). 1 test passed.", usage=TokenUsage(total_tokens=1500)), True),
    (LLMResponse(text="Too expensive", usage=TokenUsage(total_tokens=1501)), False),
    (LLMResponse(text="Unmetered"), False),
    (LLMResponse(text="Over cap", usage=TokenUsage(completion_tokens=385, total_tokens=501)), False),
    (LLMResponse(text="Incomplete", raw_finish_reason="length", usage=TokenUsage(total_tokens=99)), False),
    (LLMResponse(text="   ", usage=TokenUsage(total_tokens=99)), False),
    (request("write_file", 3, 100), False),
])
def test_grace_is_terminal_and_fully_metered(tmp_path, task, box, final, success):
    responses = [request("write_file", 1, 4000), request("run_tests", 2, 5000), final]
    schemas = []

    def answer(messages, tools, turn):
        schemas.append(tools)
        return responses[turn]

    client = MockLLMClient(policy=answer)
    tools = registry([PASS])
    write = tools.get("write_file")
    write.handler = Mock(return_value="Saved")
    trace = runtime(tmp_path, client, max_tokens=10000, max_steps=4, verify_before_stop=True).run(
        task, box, registry=tools)
    assert grace_allowance(10000) == 500 and grace_allowance(96000) == 2048
    assert client.call_count == 3 and client.summarize_calls == 0, trace.error
    assert schemas[0] and schemas[1] and schemas[2] == []
    write.handler.assert_called_once()
    assert trace.steps[-1].guardrail_event == "grace_turn"
    assert trace.total_usage.total_tokens == 9000 + final.usage.total_tokens
    assert len(client.recorded_calls[-1]) == 2
    assert "tests/test_parse.py" in client.recorded_calls[-1][1]["content"]
    assert (trace.status == RunStatus.COMPLETED) == success
    assert bool(trace.final_summary) == success
    if final.tool_calls:
        assert not trace.steps[-1].tool_results[0].ok


@pytest.mark.parametrize("outcome,dirty,judge,steps", [
    (FAIL, True, False, 4), ("[TIMEOUT | 20ms]", True, False, 4),
    (PASS, False, False, 4), (PASS, True, True, 4), (PASS, True, False, 2),
])
def test_grace_cannot_bypass_other_limits(tmp_path, task, box, outcome, dirty, judge, steps):
    if not dirty:
        box.git_diff.return_value = ""
    client = MockLLMClient([request("write_file", 1, 4000), request("run_tests", 2, 5000)])
    trace = runtime(tmp_path, client, max_tokens=10000, max_steps=steps, goal_judge=judge).run(
        task, box, registry=registry([outcome]))
    assert client.call_count == 2
    assert trace.stop_reason == ("max_steps_reached" if steps == 2 else "token_budget_exceeded"), trace.error


def test_unexpected_slight_overrun_counts_as_final_turn_without_retry(tmp_path, task, box):
    client = MockLLMClient([request("write_file", 1, 2000), request("run_tests", 2, 2000),
                            LLMResponse(text="Fixed. Test passed.", usage=TokenUsage(total_tokens=6050))])
    trace = runtime(tmp_path, client, max_tokens=10000).run(task, box, registry=registry([PASS]))
    assert len(client.recorded_calls[-1]) > 2  # regular request, no special summary prompt
    assert trace.steps[-1].guardrail_event == "grace_turn"
    assert trace.total_usage.total_tokens == 10050 and client.call_count == 3
    assert trace.status == RunStatus.COMPLETED


@pytest.mark.parametrize("first,second,expected_calls", [(4000, 5000, 2), (2000, 2000, 3)])
def test_disable_grace_keeps_preflight_and_strict_after_call_limit(tmp_path, task, box, first, second, expected_calls):
    client = MockLLMClient([request("write_file", 1, first), request("run_tests", 2, second),
                            LLMResponse(text="Done", usage=TokenUsage(total_tokens=6050))])
    trace = runtime(tmp_path, client, max_tokens=10000, enable_grace_turn=False).run(
        task, box, registry=registry([PASS]))
    assert trace.stop_reason == "token_budget_exceeded", trace.error
    assert client.call_count == expected_calls and not trace.final_summary
    assert all(step.guardrail_event != "grace_turn" for step in trace.steps)


def test_cancellation_during_grace_keeps_usage(tmp_path, task, box):
    from threading import Event

    stop = Event()
    def answer(messages, tools, turn):
        if turn == 2:
            stop.set()
            return LLMResponse(text="Late", usage=TokenUsage(total_tokens=1200))
        return request("run_tests" if turn else "write_file", turn, 4000 if not turn else 5000)

    client = MockLLMClient(policy=answer)
    trace = runtime(tmp_path, client, max_tokens=10000).run(task, box, registry=registry([PASS]), cancel_event=stop)
    assert trace.status == RunStatus.ABORTED and trace.total_usage.total_tokens == 10200
    assert not trace.final_summary


@pytest.mark.parametrize("api,key", [("chat", "max_completion_tokens"), ("responses", "max_output_tokens")])
def test_grace_limits_are_local_to_one_provider_request(api, key):
    client = OpenAIRelayClient.__new__(OpenAIRelayClient)
    client.model_name = "test"
    client._configured_mode = client._detected_mode = api
    client._max_retries = 0
    client._output_limit = None
    client._client = Mock()
    create = client._client.chat.completions.create if api == "chat" else client._client.responses.create
    create.side_effect = RuntimeError("captured")
    with pytest.raises(RuntimeError, match="captured"):
        client.finish_text([{"role": "user", "content": "summary"}], limit=384)
    assert create.call_args.kwargs[key] == 384 and "tools" not in create.call_args.kwargs
    assert client._output_limit is None


@pytest.mark.parametrize("target,after,state", [
    ("tests/test_parse.py", FAIL, "same_failures"),
    ("", FAIL, "unknown"),
    ("tests/test_parse.py", FAIL.replace("test_one", "test_two"), "changed"),
    ("tests/test_parse.py", FAIL.replace("1 failed", "2 failed"), "unknown"),
])
def test_scope_matches_full_summary_before_truncation(tmp_path, task, box, target, after, state):
    client = MockLLMClient([
        request("run_tests", 1, 100), request("write_file", 2, 100), request("run_tests", 3, 100, target=target),
        LLMResponse(text="Tests still fail."), LLMResponse(text="Reported failing tests."),
    ])
    trace = runtime(tmp_path, client, verify_before_stop=True).run(
        task, box, registry=registry([FAIL, after], output_limit=80))
    assert trace.steps[0].tool_results[0].test_baseline == "recorded"
    assert trace.steps[2].tool_results[0].test_baseline == state
    assert trace.steps[3].guardrail_event == "stop_verification_nudge"
    assert failure_digest(FAIL.replace("1 failed", "1 failed, 1 error")) is None
    tracker = EscalationTracker(edited_once=True)
    step = trace.steps[2]
    decision = tracker.observe_step(step.tool_calls, step.tool_results, step_index=3, max_steps=10,
                                    remaining_tokens=8000, max_tokens=10000)
    assert decision.unlock_ast == (state != "same_failures")


@pytest.mark.parametrize("before,expected", [([PASS], "changed"), ([PASS, FAIL], "unknown")])
def test_previously_passing_and_inconsistent_baselines(tmp_path, task, box, before, expected):
    client = MockLLMClient([*[request("run_tests", i, 100) for i in range(len(before))],
                            request("write_file", 3, 100), request("run_tests", 4, 100), LLMResponse(text="Fail")])
    trace = runtime(tmp_path, client).run(task, box, registry=registry(before + [FAIL]))
    assert trace.steps[-2].tool_results[0].test_baseline == expected


def test_budget_pressure_offloads_consumed_results_without_llm(tmp_path):
    llm = MockLLMClient([])
    compact = runtime(tmp_path, llm).compactor
    messages = [{"role": "user", "content": "Inspect."}]
    for i in range(6):
        messages.extend([{"role": "assistant", "tool_calls": [{"id": str(i)}]},
                         {"role": "tool", "tool_call_id": str(i), "content": str(i) * 3100}])
    tail = [dict(m) for m in messages[-8:]]
    result, events, usage = compact.prepare("economy", 1, messages, 32000, llm, economize=True)
    assert [event.level for event in events] == ["L2_micro"]
    assert events[0].chars_after < events[0].chars_before < 32000
    assert result[-8:] == tail and result[0]["content"] == "Inspect."
    assert "[micro-compacted]" in result[2]["content"]
    assert not usage.total_tokens and not llm.summarize_calls
