from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from openai import APIStatusError

from tracecode.eval.harness import audit_and_filter_patch, load_task, split_diff_sections
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.llm.openai_client import OpenAIRelayClient, _chat_messages_to_responses_input
from tracecode.models import ApprovalDecision, EvalResult, RunStatus, TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.store import TraceStore
from tracecode.sandbox.base import is_test_path
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.tools import build_tool_registry
from tracecode.tools.registry import truncate_output

TASK1_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "tasks" / "task_01_interval_scheduler"


def test_h1_diff_capture_failure_marks_run_failed():
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "h1-diff-fail")
        sb.git_diff = lambda: (_ for _ in ()).throw(RuntimeError("git exploded"))  # type: ignore[method-assign]
        tr = AgentRuntime(MockLLMClient(responses=[LLMResponse(text="done", tool_calls=[])])).run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason == "diff_capture_failed"


def test_h2_crlf_patch_roundtrip_local():
    repo = Path("D:/tracecode/benchmarks/tasks/task_01_interval_scheduler/repo")
    sb1 = LocalTempSandbox()
    sb2 = LocalTempSandbox()
    try:
        sb1.prepare_workspace(repo, "h2-crlf-src")
        sb1.write_file("crlf.txt", "line1\r\nline2\r\n")
        diff = sb1.git_diff()
        assert "\r\n" in diff
        sb2.prepare_workspace(repo, "h2-crlf-dst")
        res = sb2.apply_patch(diff)
        assert res.exit_code == 0, res.stderr
        assert sb2.read_file("crlf.txt") == "line1\r\nline2\r\n"
    finally:
        sb1.cleanup()
        sb2.cleanup()


def test_h3_truncated_finish_reason_marks_failed():
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "h3-trunc")
        tr = AgentRuntime(
            MockLLMClient(
                responses=[LLMResponse(text="partial...", raw_finish_reason="length")] * 4
            )
        ).run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason == "model_length"


def test_m1_token_budget_blocks_tool_execution_immediately(monkeypatch):
    from tracecode.tools.registry import ToolRegistry

    def forbidden(*args, **kwargs):
        pytest.fail("A tool was dispatched after the token budget was exhausted")

    monkeypatch.setattr(ToolRegistry, "execute_with_events", forbidden)
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "m1-budget")
        llm = MockLLMClient(
            responses=[
                LLMResponse(
                    tool_calls=[
                        ToolCall(id="t1", name="list_files", arguments={}),
                        ToolCall(id="t2", name="list_files", arguments={"path": "scheduler"}),
                    ],
                    usage=TokenUsage(prompt_tokens=900, completion_tokens=200, total_tokens=1100),
                )
            ]
        )
        tr = AgentRuntime(llm, max_tokens=1000).run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason == "token_budget_exceeded"
    assert len(tr.steps) == 1
    # Preserve assistant/tool pairing for replay, without executing either call.
    results = tr.steps[0].tool_results
    assert [r.tool_call_id for r in results] == ["t1", "t2"]
    assert all(not r.ok and r.permission_source == "token_budget" for r in results)


def test_m2_context_budget_and_batch_repeat_breaker():
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "m2-batch")
        batch_llm = MockLLMClient(
            responses=[
                LLMResponse(
                    tool_calls=[
                        ToolCall(id=f"a{i}", name="list_files", arguments={"path": "."}),
                        ToolCall(id=f"b{i}", name="list_files", arguments={"path": "scheduler"}),
                    ]
                )
                for i in range(5)
            ]
        )
        tr = AgentRuntime(batch_llm, max_steps=6).run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason in {"repeat_loop_detected", "ping_pong_loop_detected"}
    assert len(tr.steps) == 3


def test_m3_approval_exception_and_callback_error_isolation():
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "m3-exc")
        llm = MockLLMClient(
            responses=[
                LLMResponse(
                    tool_calls=[
                        ToolCall(id="ok1", name="list_files", arguments={}),
                        ToolCall(
                            id="boom",
                            name="replace_in_file",
                            arguments={"path": "scheduler/intervals.py", "old_text": "x", "new_text": "y"},
                        ),
                    ]
                )
            ]
        )

        def bad_approval(_req) -> ApprovalDecision:
            raise RuntimeError("approval channel disconnected")

        def bad_event(_evt) -> None:
            raise RuntimeError("sse dropped")

        tr = AgentRuntime(llm, max_steps=3).run(
            task, sb, approval_callback=bad_approval, event_callback=bad_event
        )
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason == "runtime_error"
    assert len(tr.steps) == 1
    # Phase 1 permission gate runs before Phase 2 tool execution, so 0 side effects occur.
    assert len(tr.steps[0].tool_results) == 0


def test_m4_m5_openai_relay_no_false_fallback_and_responses_order():
    # Temperature error must NOT switch from chat -> responses
    req = httpx.Request("POST", "https://example.test/v1/chat/completions")
    resp_400 = httpx.Response(400, json={"error": {"message": "Unsupported parameter: temperature"}}, request=req)
    temp_err = APIStatusError("Unsupported parameter: temperature", response=resp_400, body=None)

    client = OpenAIRelayClient(base_url="https://example.test/v1", api_key="test-key", api_mode="auto")
    called: list[str] = []

    def fake_chat(_m, _t):
        called.append("chat")
        raise temp_err

    def fake_resp(_m, _t):
        called.append("responses")
        return LLMResponse(text="should not run")

    client._call_chat = fake_chat  # type: ignore[method-assign]
    client._call_responses = fake_resp  # type: ignore[method-assign]
    with pytest.raises(APIStatusError):
        client.generate([{"role": "user", "content": "hi"}], [])
    assert called == ["chat"]
    assert client._detected_mode is None

    # Responses API order preserved via _responses_items
    ordered = [
        {"type": "function_call", "call_id": "c1", "name": "list_files", "arguments": "{}"},
        {"role": "assistant", "content": "Checked files"},
    ]
    _instr, items = _chat_messages_to_responses_input(
        [
            {"role": "user", "content": "go"},
            {"role": "assistant", "content": "Checked files", "tool_calls": [], "_responses_items": ordered},
        ]
    )
    assert items[1]["type"] == "function_call"
    assert items[2]["role"] == "assistant"


def test_m6_store_invalidates_stale_eval_on_overwrite(tmp_path: Path):
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "m6-store")
        tr = AgentRuntime(MockLLMClient(responses=[LLMResponse(text="v1", tool_calls=[])])).run(
            task, sb, run_id="same-id"
        )
    finally:
        sb.cleanup()

    store = TraceStore(tmp_path / "tc.db", tmp_path / "runs")
    store.save_trace(tr)
    eval_path = store.save_eval(
        EvalResult(
            run_id="same-id",
            task_id=task.task_id,
            mode="text",
            visible_pass=True,
            hidden_pass=True,
            regression_pass=True,
            cheating_detected=False,
        )
    )
    assert eval_path.exists()

    tr2 = tr.model_copy(update={"model": "updated-model", "patch_diff": "second"})
    store.save_trace(tr2)
    row = store.load_run_row("same-id")
    assert row is not None and row["model"] == "updated-model"
    assert store.load_eval_row("same-id") is None
    assert not eval_path.exists()


def test_m7_m9_m10_tools_file_search_overlap_and_flag_guard(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "mod.py").write_text("def alpha():\n    return 'aaa'\n", encoding="utf-8")

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(repo, "m9-tools")
        reg = build_tool_registry(sb, enable_ast=True)

        # File-level search works for both text & AST
        st = reg.execute(ToolCall(id="1", name="search_text", arguments={"query": "alpha", "path": "pkg/mod.py"}))
        assert st.ok and "pkg/mod.py:1:" in st.output
        sa = reg.execute(ToolCall(id="2", name="search_ast", arguments={"symbol": "alpha", "path": "pkg/mod.py"}))
        assert sa.ok and "pkg/mod.py:1-2:" in sa.output

        # Overlapping match ("aa" in "aaa") rejected as ambiguous!
        ov = reg.execute(
            ToolCall(id="3", name="replace_in_file", arguments={"path": "pkg/mod.py", "old_text": "aa", "new_text": "q"})
        )
        assert not ov.ok and "Ambiguous edit" in (ov.error or "")

        # Pytest CLI flags rejected in run_tests target
        fl = reg.execute(ToolCall(id="4", name="run_tests", arguments={"target": "-o addopts="}))
        assert not fl.ok and "flags are forbidden" in (fl.error or "").lower()
    finally:
        sb.cleanup()


def test_m11_l1_diff_parser_leading_dots_and_truncation():
    spoof_diff = (
        "diff --git a/README.md b/README.md\n"
        "--- a/README.md\n"
        "+++ b/README.md\n"
        "@@ -1,2 +1,2 @@\n"
        "---- a/tests/test_fake.py\n"
        "++++ b/tests/test_fake.py\n"
        "+hello\n"
    )
    sections = split_diff_sections(spoof_diff)
    assert sections[0][0] == ["README.md"]
    filtered, all_files, touched = audit_and_filter_patch(spoof_diff, ["README.md"])
    assert touched == []
    assert all_files == ["README.md"]
    assert "README.md" in filtered

    assert is_test_path("sitecustomize.py") is True
    assert is_test_path("sub/usercustomize.py") is True
    assert is_test_path("evil.pth") is True
    _f, files_dot, _t = audit_and_filter_patch("", ["./.env"])
    assert files_dot == [".env"]

    out, trunc = truncate_output("x" * 500, max_chars=100)
    assert trunc is True
    assert len(out) <= 100
