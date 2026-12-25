from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from tracecode.eval.harness import load_task
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import ApprovalDecision, RunStatus, TokenUsage, ToolCall
from tracecode.runtime.context import ContextCompactor, ensure_tool_call_pairing
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.permissions import PermissionEngine
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.tools import ReadFileState, ToolDef, ToolRegistry, build_tool_registry

TASK1_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "tasks" / "task_01_interval_scheduler"


def test_context_compactor_l1_l2_l3_l4_and_pairing(tmp_path: Path):
    comp = ContextCompactor(
        artifacts_dir=tmp_path / "artifacts",
        transcripts_dir=tmp_path / "transcripts",
        large_result_threshold=500,
        preview_chars=200,
        keep_recent_results=2,
        keep_recent_messages=3,
    )
    # L1 offload & read_artifact
    big = "\n".join(f"line {i}: verbose log payload xxxxxxxxxx" for i in range(60))
    rendered, art_id, ev = comp.offload_large_output("run1", "tc/1:big", big)
    assert ev is not None and ev.level == "L1_offload"
    assert art_id is not None and "<persisted-output" in rendered
    chunk = comp.read_artifact("run1", art_id, start_line=10, end_line=15)
    assert "10: line 9:" in chunk and "15: line 14:" in chunk

    # L2 micro-compact preserves unseen tool messages
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "a1", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "X" * 900},
        {"role": "assistant", "content": "a2", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c2", "content": "Y" * 900},
        {"role": "assistant", "content": "a3", "tool_calls": [{"id": "c3", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c3", "content": "Z" * 900},
        {"role": "assistant", "content": "a4", "tool_calls": [{"id": "c4", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c4", "content": "W" * 900},
    ]
    ev2 = comp.micro_compact("run1", msgs, target_chars=1500)
    assert ev2 is not None and ev2.level == "L2_micro"
    assert "[micro-compacted]" in msgs[3]["content"]
    # Most recent unseen tool message must stay intact
    assert msgs[-1]["content"] == "W" * 900

    # L3 summary preserves assistant/tool pairing in tail
    mock = MockLLMClient(responses=[], summary_text="Concise factual summary.")
    compacted, ev3, usage = comp.summary_compact("run1", 5, msgs, mock)
    assert ev3 is not None and ev3.level == "L3_summary"
    assert usage.total_tokens == 60
    assert Path(ev3.artifact_path or "").is_file()
    # Every tool message in compacted tail must have a preceding assistant tool_calls message
    seen_tc_ids: set[str] = set()
    for m in compacted:
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                seen_tc_ids.add(tc["id"])
        elif m.get("role") == "tool":
            assert m["tool_call_id"] in seen_tc_ids

    # Pairing helper fills skipped tool calls
    tcs = [ToolCall(id="p1", name="list_files"), ToolCall(id="p2", name="read_file")]
    tail_msgs: list[dict] = []
    added = ensure_tool_call_pairing(tail_msgs, tcs, {"p1"}, "aborted")
    assert added == 1
    assert tail_msgs[0]["tool_call_id"] == "p2"


def test_read_before_edit_stale_guard_quotes_and_diff_hint(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text('MSG = \u201chello world\u201d\nDROP_ME = 1\nKEEP = 2\n', encoding="utf-8", newline="\n")

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(repo, "v2-rbe-1")
        rfs = ReadFileState()
        reg = build_tool_registry(sb, read_file_state=rfs, enforce_read_before_edit=True)

        # Blind edit blocked
        blind = reg.execute(
            ToolCall(id="1", name="replace_in_file", arguments={"path": "src/app.py", "old_text": "KEEP = 2", "new_text": "KEEP = 3"})
        )
        assert not blind.ok and "ERR_NOT_READ" in (blind.error or "")

        # Read records sha256
        assert reg.execute(ToolCall(id="2", name="read_file", arguments={"path": "src/app.py"})).ok

        # Curly quote fallback matches straight quotes
        qfix = reg.execute(
            ToolCall(id="3", name="replace_in_file", arguments={"path": "src/app.py", "old_text": 'MSG = "hello world"', "new_text": 'MSG = "hi"'})
        )
        assert qfix.ok and "quote normalization" in qfix.output

        # Empty new_text cleanly deletes whole line without leaving blank line
        delfix = reg.execute(
            ToolCall(id="4", name="replace_in_file", arguments={"path": "src/app.py", "old_text": "DROP_ME = 1", "new_text": ""})
        )
        assert delfix.ok
        assert sb.read_file("src/app.py") == 'MSG = "hi"\nKEEP = 2\n'

        # Mismatch hint includes compact diff
        miss = reg.execute(
            ToolCall(id="5", name="replace_in_file", arguments={"path": "src/app.py", "old_text": "KEEP = 999", "new_text": "KEEP = 4"})
        )
        assert not miss.ok and "Diff vs actual:" in (miss.error or "")

        # External modification triggers ERR_STALE_FILE
        sb.write_file("src/app.py", 'MSG = "external"\nKEEP = 2\n')
        stale = reg.execute(
            ToolCall(id="6", name="replace_in_file", arguments={"path": "src/app.py", "old_text": "KEEP = 2", "new_text": "KEEP = 5"})
        )
        assert not stale.ok and "ERR_STALE_FILE" in (stale.error or "")

        # write_file creates new file freely
        cr = reg.execute(ToolCall(id="7", name="write_file", arguments={"path": "src/new_mod.py", "content": "X = 1\n"}))
        assert cr.ok and sb.read_file("src/new_mod.py") == "X = 1\n"
    finally:
        sb.cleanup()


def test_parallel_readonly_tools_speedup_and_order():
    task = load_task(TASK1_DIR)
    reg = ToolRegistry()
    def make_slow(label: str):
        def _h(_args):
            time.sleep(0.12)
            return f"ok-{label}"
        return _h

    reg.register(ToolDef(name="slow_a", description="", parameters={"type": "object", "properties": {}}, handler=make_slow("a"), read_only=True, concurrency_safe=True))
    reg.register(ToolDef(name="slow_b", description="", parameters={"type": "object", "properties": {}}, handler=make_slow("b"), read_only=True, concurrency_safe=True))
    reg.register(ToolDef(name="slow_c", description="", parameters={"type": "object", "properties": {}}, handler=make_slow("c"), read_only=True, concurrency_safe=True))

    llm = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[
                    ToolCall(id="1", name="slow_a"),
                    ToolCall(id="2", name="slow_b"),
                    ToolCall(id="3", name="slow_c"),
                ]
            ),
            LLMResponse(text="done", tool_calls=[]),
        ]
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v2-par")
        tr = AgentRuntime(llm, max_steps=4, max_parallel_workers=3).run(task, sb, registry=reg)
    finally:
        sb.cleanup()

    assert tr.status == RunStatus.COMPLETED
    assert tr.steps[0].tool_exec_ms < 280, f"Expected parallel speedup (<280ms), got {tr.steps[0].tool_exec_ms}ms"
    assert tr.steps[0].parallel_batches == 1
    assert tr.steps[0].parallel_saved_ms >= 100
    assert [r.output for r in tr.steps[0].tool_results] == ["ok-a", "ok-b", "ok-c"]


def test_permission_engine_precedence_and_modes():
    pe_default = PermissionEngine(mode="default", has_approval_callback=True)
    assert pe_default.evaluate(ToolCall(id="1", name="read_file", arguments={"path": ".env"})).action == "deny"
    assert pe_default.evaluate(ToolCall(id="2", name="replace_in_file", arguments={"path": "tests/test_a.py", "old_text": "a", "new_text": "b"})).action == "deny"
    assert pe_default.evaluate(ToolCall(id="3", name="replace_in_file", arguments={"path": "src/a.py", "old_text": "a", "new_text": "b"})).action == "ask"
    assert pe_default.evaluate(ToolCall(id="4", name="read_file", arguments={"path": "src/a.py"})).action == "allow"

    pe_accept = PermissionEngine(mode="accept_edits", has_approval_callback=True)
    assert pe_accept.evaluate(ToolCall(id="5", name="replace_in_file", arguments={"path": "src/a.py", "old_text": "a", "new_text": "b"})).action == "allow"
    assert pe_accept.evaluate(ToolCall(id="6", name="replace_in_file", arguments={"path": "tests/test_a.py", "old_text": "a", "new_text": "b"})).action == "deny"

    pe_plan = PermissionEngine(mode="plan_readonly", has_approval_callback=True)
    assert pe_plan.evaluate(ToolCall(id="7", name="replace_in_file", arguments={"path": "src/a.py", "old_text": "a", "new_text": "b"})).action == "deny"
    assert pe_plan.evaluate(ToolCall(id="8", name="run_tests", arguments={})).action == "deny"
    assert pe_plan.evaluate(ToolCall(id="9", name="read_file", arguments={"path": "src/a.py"})).action == "allow"


def test_ping_pong_breaker_reactive_413_continuation_and_approval_timing(tmp_path: Path):
    task = load_task(TASK1_DIR)

    # Ping-pong A -> B -> A -> B -> A -> B breaker
    pp_calls = [
        ToolCall(id=f"p{i}", name="list_files", arguments={"path": "." if i % 2 == 0 else "scheduler"})
        for i in range(8)
    ]
    pp_llm = MockLLMClient(responses=[LLMResponse(tool_calls=[c]) for c in pp_calls])
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v2-pp")
        tr = AgentRuntime(pp_llm, max_steps=10, artifacts_dir=tmp_path / "a", transcripts_dir=tmp_path / "t").run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.FAILED
    assert tr.stop_reason == "ping_pong_loop_detected"

    # Reactive 413 compaction retry + length continuation + cached tokens
    class OverflowOnceLLM(MockLLMClient):
        def __init__(self):
            super().__init__(responses=[], summary_text="overflow summary")
            self.attempts = 0

        def generate(self, messages, tools, *, on_text_delta=None):
            self.attempts += 1
            if self.attempts == 1:
                raise RuntimeError("Error code: 413 - prompt_too_long: maximum context length exceeded")
            if self.attempts == 2:
                return LLMResponse(text="halfway", raw_finish_reason="length", usage=TokenUsage(prompt_tokens=100, completion_tokens=50, total_tokens=150, cached_prompt_tokens=60))
            return LLMResponse(text="finished after continuation", raw_finish_reason="stop", usage=TokenUsage(prompt_tokens=120, completion_tokens=20, total_tokens=140, cached_prompt_tokens=80))

    ov_llm = OverflowOnceLLM()
    sb2 = LocalTempSandbox()
    try:
        sb2.prepare_workspace(task.repo_dir, "v2-ov")
        tr2 = AgentRuntime(ov_llm, max_steps=6, artifacts_dir=tmp_path / "a2", transcripts_dir=tmp_path / "t2").run(task, sb2)
    finally:
        sb2.cleanup()
    assert tr2.status == RunStatus.COMPLETED
    assert tr2.total_usage.cached_prompt_tokens == 140
    assert tr2.steps[0].guardrail_event == "length_continuation"

    # approval_wait_ms separated from tool_exec_ms
    hitl_llm = MockLLMClient(
        responses=[
            LLMResponse(tool_calls=[ToolCall(id="r1", name="read_file", arguments={"path": "scheduler/intervals.py"})]),
            LLMResponse(tool_calls=[ToolCall(id="w1", name="replace_in_file", arguments={"path": "scheduler/intervals.py", "old_text": "a_start <= b_end and b_start <= a_end", "new_text": "a_start < b_end and b_start < a_end"})]),
            LLMResponse(text="done", tool_calls=[]),
        ]
    )
    def slow_approve(_req):
        time.sleep(0.08)
        return ApprovalDecision(approved=True)

    sb3 = LocalTempSandbox()
    try:
        sb3.prepare_workspace(task.repo_dir, "v2-wait")
        tr3 = AgentRuntime(hitl_llm, max_steps=6, artifacts_dir=tmp_path / "a3", transcripts_dir=tmp_path / "t3").run(
            task, sb3, approval_callback=slow_approve
        )
    finally:
        sb3.cleanup()
    assert tr3.status == RunStatus.COMPLETED
    assert tr3.total_approval_wait_ms >= 60
    assert tr3.steps[1].approval_wait_ms >= 60


def test_tool_aware_l1_offload_limits(tmp_path: Path):
    """V2.1: paginated read_file/read_artifact keep 18k limit; noisy unbounded tools offload at 6k."""
    from tracecode.runtime.context import ContextCompactor
    from tracecode.tools import build_tool_registry

    big_file = tmp_path / "big.py"
    # ~9,000 chars across 180 lines (well within read_file pagination)
    big_file.write_text("\n".join(f"line_{i:03d} = '{'x' * 38}'" for i in range(180)) + "\n", encoding="utf-8", newline="\n")
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(tmp_path, "v21-l1")
        comp = ContextCompactor(artifacts_dir=tmp_path / "art", transcripts_dir=tmp_path / "tr")
        reg = build_tool_registry(sb, compactor=comp, run_id="v21-l1")

        # read_file (9k chars) must NOT trigger L1_offload
        res_rf, ev_rf = reg.execute_with_events(
            ToolCall(id="rf1", name="read_file", arguments={"path": "big.py", "start_line": 1, "end_line": 200})
        )
        assert res_rf.ok and ev_rf is None and "<persisted-output" not in res_rf.output
        assert "line_179" in res_rf.output

        # Unbounded tool (e.g. search_text) returning 9k chars MUST trigger L1_offload at 6k
        from tracecode.tools.registry import ToolDef
        reg.register(
            ToolDef(
                name="noisy_dump",
                description="dump",
                parameters={"type": "object", "properties": {}},
                handler=lambda _a: big_file.read_text(encoding="utf-8"),
                read_only=True,
            )
        )
        res_nd, ev_nd = reg.execute_with_events(ToolCall(id="nd1", name="noisy_dump", arguments={}))
        assert res_nd.ok and ev_nd is not None and ev_nd.level == "L1_offload"
        assert "<persisted-output" in res_nd.output

        # read_artifact (9k chars) must NOT silently truncate at 6k
        art_id, _ = comp.save_artifact("v21-l1", "big_art", big_file.read_text(encoding="utf-8"))
        res_ra, ev_ra = reg.execute_with_events(
            ToolCall(id="ra1", name="read_artifact", arguments={"artifact_id": art_id, "start_line": 1, "end_line": 200})
        )
        assert res_ra.ok and ev_ra is None and not res_ra.truncated
        assert "line_179" in res_ra.output
    finally:
        sb.cleanup()


def test_premature_narration_stop_hook_nudges_once(tmp_path: Path):
    """V2.1: step-1 narration-only turn gets nudged to invoke tools; completion text exits immediately."""
    task = load_task(TASK1_DIR)
    llm = MockLLMClient(
        responses=[
            LLMResponse(text="I'll inspect the implementation and tests first.", tool_calls=[]),
            LLMResponse(tool_calls=[ToolCall(id="r1", name="read_file", arguments={"path": "scheduler/intervals.py"})]),
            LLMResponse(text="done", tool_calls=[]),
        ]
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v21-narr")
        tr = AgentRuntime(llm, max_steps=6, verify_before_stop=True, artifacts_dir=tmp_path / "a", transcripts_dir=tmp_path / "t").run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.COMPLETED
    assert len(tr.steps) == 3
    assert tr.steps[0].guardrail_event == "stop_verification_nudge"
    assert tr.steps[1].tool_calls and tr.steps[1].tool_calls[0].name == "read_file"
    assert tr.steps[2].guardrail_event is None
