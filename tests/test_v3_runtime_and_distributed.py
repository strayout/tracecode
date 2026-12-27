from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tracecode.config import Settings
from tracecode.eval.harness import load_task
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.mcp.client import McpManager, StdioMcpConnection
from tracecode.models import (
    ApprovalDecision,
    RunStatus,
    RunTrace,
    TaskSpec,
    TokenUsage,
    ToolCall,
)
from tracecode.runtime.context import (
    MAX_CONSECUTIVE_AUTOCOMPACT_FAILURES,
    POST_COMPACT_MAX_FILE_CHARS,
    ContextCompactor,
    sanitize_artifact_id,
)
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.router import ComplexityRouter
from tracecode.runtime.subagent import make_explore_subagent_tool
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.server.app import create_app
from tracecode.server.event_bus import InMemoryEventBus, RedisEventBus
from tracecode.server.manager import RunManager
from tracecode.storage.sqlite_repo import SqliteTraceRepository
from tracecode.tools import ReadFileState, ToolDef, ToolRegistry, build_tool_registry

ROOT = Path(__file__).resolve().parent.parent
TASK1_DIR = ROOT / "benchmarks" / "tasks" / "task_01_interval_scheduler"


# ─────────────────────────────────────────────────────────────────────────────
# 1. Models & SQLite persistence for new V3 RunTrace fields
# ─────────────────────────────────────────────────────────────────────────────
def test_v3_runtrace_fields_and_sqlite_roundtrip(tmp_path: Path):
    # Backwards-compatible defaults on older trace JSON without V3 fields
    legacy_json = json.dumps(
        {
            "run_id": "legacy-v2-run",
            "task_id": "t1",
            "mode": "text",
            "model": "m1",
            "sandbox_backend": "local_temp",
        }
    )
    parsed = RunTrace.model_validate_json(legacy_json)
    assert parsed.cache_break_events == []
    assert parsed.selected_mode_reason == ""
    assert parsed.goal_judge_events == []

    # Roundtrip with populated V3 fields
    repo = SqliteTraceRepository(tmp_path / "v3.db", tmp_path / "runs")
    tr = RunTrace(
        run_id="v3-fields-run",
        task_id="t1",
        mode="explore",
        model="mock",
        sandbox_backend="local_temp",
        status=RunStatus.COMPLETED,
        cache_break_events=[{"step_index": 3, "prev_cached": 10000, "cur_cached": 5000, "drop_tokens": 5000}],
        selected_mode_reason="Selected explore mode (source_files=6>=5).",
        goal_judge_events=[{"step_index": 4, "ok": True, "impossible": False, "reason": "All tests pass.", "tokens": 55}],
    )
    repo.save_trace(tr)
    loaded = repo.load_full_run("v3-fields-run")
    assert loaded is not None
    tr2, _ = loaded
    assert tr2.cache_break_events == tr.cache_break_events
    assert tr2.selected_mode_reason == tr.selected_mode_reason
    assert tr2.goal_judge_events == tr.goal_judge_events


# ─────────────────────────────────────────────────────────────────────────────
# 2. Isolated Read-Only explore_codebase Subagent
# ─────────────────────────────────────────────────────────────────────────────
def test_explore_subagent_isolation_no_recursion_and_cancellation(tmp_path: Path):
    task = load_task(TASK1_DIR)
    seen_tool_sets: list[set[str]] = []
    seen_message_counts: list[int] = []

    def _sub_policy(messages: list[dict[str, Any]], tools: list[dict[str, Any]], turn: int) -> LLMResponse:
        tool_names = {t["function"]["name"] for t in tools}
        seen_tool_sets.append(tool_names)
        seen_message_counts.append(len(messages))
        if turn == 0:
            return LLMResponse(
                text="Inspecting intervals.py via read-only tools",
                tool_calls=[
                    ToolCall(id="sub1", name="search_ast", arguments={"symbol": "intervals_overlap"}),
                    ToolCall(id="sub2", name="read_file", arguments={"path": "scheduler/intervals.py"}),
                ],
                usage=TokenUsage(prompt_tokens=150, completion_tokens=40, total_tokens=190),
            )
        return LLMResponse(
            text="Root cause: scheduler/intervals.py line 5 uses <= instead of < for half-open intervals.",
            tool_calls=[],
            usage=TokenUsage(prompt_tokens=220, completion_tokens=30, total_tokens=250),
        )

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v3-explore-iso")
        sub_llm = MockLLMClient(policy=_sub_policy)
        tool = make_explore_subagent_tool(sb, sub_llm, max_steps=4, max_tokens=15000)
        assert tool.name == "explore_codebase"
        assert tool.read_only is True
        assert tool.concurrency_safe is False

        report = tool.handler({"query": "Find overlap bug in scheduler", "focus_paths": "scheduler/"})
        assert "Explore Subagent Report" in report
        assert "scheduler/intervals.py" in report
        assert "Tokens spent: 440" in report

        # Strictly read-only tools only: NO write/edit/run_tests/run_python/explore_codebase
        assert seen_tool_sets[0] == {
            "list_files",
            "search_text",
            "read_file",
            "search_ast",
            "read_symbol",
            "find_references",
            "repo_map",
        }
        assert seen_message_counts[0] == 2  # fresh [system, user] only
        assert sb.modified_files() == []

        # Parent cancellation immediately prevents subagent execution
        cancel = threading.Event()
        cancel.set()
        cancel_tool = make_explore_subagent_tool(sb, MockLLMClient(responses=[]), parent_cancel_event=cancel)
        cancelled_out = cancel_tool.handler({"query": "Check planner"})
        assert "status=aborted" in cancelled_out

        # AgentRuntime with mode="explore" automatically registers explore_codebase
        parent_tools_seen: list[set[str]] = []

        def _parent_policy(messages, tools, turn):
            tset = {t["function"]["name"] for t in tools}
            parent_tools_seen.append(tset)
            if turn == 0:
                return LLMResponse(
                    text="Delegate exploration to subagent",
                    tool_calls=[
                        ToolCall(
                            id="p1",
                            name="explore_codebase",
                            arguments={"query": "Locate overlap check", "focus_paths": "scheduler/"},
                        )
                    ],
                )
            if turn == 1:
                # Inner subagent call (same LLM instance): verify NO explore_codebase (no recursion!)
                assert "explore_codebase" not in tset
                assert tset == {
                    "list_files",
                    "search_text",
                    "read_file",
                    "search_ast",
                    "read_symbol",
                    "find_references",
                    "repo_map",
                }
                return LLMResponse(text="Found bug in scheduler/intervals.py:5.", tool_calls=[])
            return LLMResponse(text="Exploration complete.", tool_calls=[])

        rt = AgentRuntime(
            MockLLMClient(policy=_parent_policy),
            max_steps=4,
            artifacts_dir=tmp_path / "a",
            transcripts_dir=tmp_path / "t",
        )
        tr = rt.run(task, sb, mode="explore")
        assert tr.status == RunStatus.COMPLETED
        assert "explore_codebase" in parent_tools_seen[0]
        assert "Explore Subagent Report" in tr.steps[0].tool_results[0].output
    finally:
        sb.cleanup()


# ─────────────────────────────────────────────────────────────────────────────
# 3. Audit #4 M7 (last_test_passed + separate nudge budgets) & Tool-less /goal Judge
# ─────────────────────────────────────────────────────────────────────────────
def test_m7_separate_nudge_budgets_and_failed_test_detection(tmp_path: Path):
    task = load_task(TASK1_DIR)
    # Step 1: premature narration -> uses narration_nudge (1/1), edit_nudge still 0/1!
    # Step 2: read_file
    # Step 3: wrong edit (still fails pytest!)
    # Step 4: run_tests -> [EXIT=1 ...] -> last_test_passed=False, ran_tests_after_edit=False!
    # Step 5: model tries to stop despite failing tests -> edit_nudge MUST still fire!
    # Step 6: model finishes (edit_nudge budget exhausted)
    llm = MockLLMClient(
        responses=[
            LLMResponse(text="I'll inspect scheduler/intervals.py first.", tool_calls=[]),
            LLMResponse(tool_calls=[ToolCall(id="r1", name="read_file", arguments={"path": "scheduler/intervals.py"})]),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="e1",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "    return a_start <= b_end and b_start <= a_end",
                            "new_text": "    return a_start < b_end and b_start <= a_end",
                        },
                    )
                ]
            ),
            LLMResponse(tool_calls=[ToolCall(id="t1", name="run_tests", arguments={})]),
            LLMResponse(text="All done, fixed the issue.", tool_calls=[]),
            LLMResponse(text="Done after nudge.", tool_calls=[]),
        ]
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v3-m7")
        rt = AgentRuntime(
            llm,
            max_steps=8,
            verify_before_stop=True,
            artifacts_dir=tmp_path / "a",
            transcripts_dir=tmp_path / "t",
        )
        tr = rt.run(task, sb)
    finally:
        sb.cleanup()

    assert tr.status == RunStatus.COMPLETED
    assert len(tr.steps) == 6
    assert tr.steps[0].guardrail_event == "stop_verification_nudge"  # narration nudge
    assert "EXIT=1" in tr.steps[3].tool_results[0].output
    assert tr.steps[4].guardrail_event == "stop_verification_nudge"  # edit nudge NOT starved!


def test_goal_judge_continue_accept_impossible_and_fail_open(tmp_path: Path):
    task = load_task(TASK1_DIR)

    # Case 1: Judge rejects first stop -> agent continues -> judge approves second stop
    class JudgeMockLLM(MockLLMClient):
        def __init__(self, responses, judge_outputs):
            super().__init__(responses=responses)
            self._judge_outputs = list(judge_outputs)
            self.judge_idx = 0

        def summarize(self, system_prompt: str, user_content: str):
            self.summarize_calls += 1
            out = self._judge_outputs[self.judge_idx]
            self.judge_idx += 1
            if isinstance(out, Exception):
                raise out
            return out, TokenUsage(prompt_tokens=30, completion_tokens=15, total_tokens=45)

    llm1 = JudgeMockLLM(
        responses=[
            LLMResponse(text="I think it is done.", tool_calls=[]),
            LLMResponse(tool_calls=[ToolCall(id="r1", name="read_file", arguments={"path": "scheduler/intervals.py"})]),
            LLMResponse(text="Verified and finished.", tool_calls=[]),
        ],
        judge_outputs=[
            json.dumps({"ok": False, "impossible": False, "reason": "No tests were run yet."}),
            json.dumps({"ok": True, "impossible": False, "reason": "Goal verified."}),
        ],
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v3-gj-1")
        tr1 = AgentRuntime(
            llm1, max_steps=6, goal_judge=True, max_goal_judges=2, artifacts_dir=tmp_path / "a1", transcripts_dir=tmp_path / "t1"
        ).run(task, sb)
    finally:
        sb.cleanup()

    assert tr1.status == RunStatus.COMPLETED
    assert len(tr1.steps) == 3
    assert tr1.steps[0].guardrail_event == "goal_judge_continue"
    assert len(tr1.goal_judge_events) == 2
    assert tr1.goal_judge_events[0]["ok"] is False
    assert tr1.goal_judge_events[1]["ok"] is True

    # Case 2: impossible=True stops immediately without forcing extra turns
    llm2 = JudgeMockLLM(
        responses=[LLMResponse(text="Cannot finish due to missing external service.", tool_calls=[])],
        judge_outputs=[json.dumps({"ok": False, "impossible": True, "reason": "Network blocked."})],
    )
    sb2 = LocalTempSandbox()
    try:
        sb2.prepare_workspace(task.repo_dir, "v3-gj-2")
        tr2 = AgentRuntime(
            llm2, max_steps=5, goal_judge=True, artifacts_dir=tmp_path / "a2", transcripts_dir=tmp_path / "t2"
        ).run(task, sb2)
    finally:
        sb2.cleanup()
    assert tr2.status == RunStatus.COMPLETED
    assert len(tr2.steps) == 1
    assert tr2.goal_judge_events[0]["impossible"] is True

    # Case 3: Malformed JSON & LLM exception fail open cleanly
    for bad_out in ["NOT VALID JSON {{{", RuntimeError("LLM judge outage")]:
        llm3 = JudgeMockLLM(
            responses=[LLMResponse(text="Finished.", tool_calls=[])],
            judge_outputs=[bad_out],
        )
        sb3 = LocalTempSandbox()
        try:
            sb3.prepare_workspace(task.repo_dir, "v3-gj-fo")
            tr3 = AgentRuntime(
                llm3, max_steps=5, goal_judge=True, artifacts_dir=tmp_path / "a3", transcripts_dir=tmp_path / "t3"
            ).run(task, sb3)
        finally:
            sb3.cleanup()
        assert tr3.status == RunStatus.COMPLETED
        assert len(tr3.steps) == 1
        assert tr3.goal_judge_events[0].get("fail_open") is True


# ─────────────────────────────────────────────────────────────────────────────
# 4. Read-Unchanged Dedup Cache
# ─────────────────────────────────────────────────────────────────────────────
def test_read_unchanged_dedup_cache_invalidation_and_legacy_gate(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "mod.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8", newline="\n")

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(repo, "v3-dedup")
        rfs = ReadFileState()
        reg = build_tool_registry(sb, read_file_state=rfs, enforce_read_before_edit=True, enable_read_dedup=True)

        # First read returns full numbered lines
        r1 = reg.execute(ToolCall(id="1", name="read_file", arguments={"path": "mod.py", "start_line": 1, "end_line": 3}))
        assert r1.ok and "1: a = 1" in r1.output

        # Exact same range with unchanged disk content -> compact dedup stub
        r2 = reg.execute(ToolCall(id="2", name="read_file", arguments={"path": "mod.py", "start_line": 1, "end_line": 3}))
        assert r2.ok and r2.output == "[file_unchanged: mod.py lines 1-3 unchanged (sha256 match); reuse earlier content]"

        # Different range -> returns content
        r3 = reg.execute(ToolCall(id="3", name="read_file", arguments={"path": "mod.py", "start_line": 2, "end_line": 3}))
        assert r3.ok and "2: b = 2" in r3.output

        # Editing clears range cache for that path -> subsequent read returns fresh content
        ed = reg.execute(
            ToolCall(id="4", name="replace_in_file", arguments={"path": "mod.py", "old_text": "a = 1", "new_text": "a = 10"})
        )
        assert ed.ok
        r4 = reg.execute(ToolCall(id="5", name="read_file", arguments={"path": "mod.py", "start_line": 1, "end_line": 3}))
        assert r4.ok and "1: a = 10" in r4.output

        # clear_range_cache() forces full re-read even if file didn't change
        rfs.clear_range_cache()
        r5 = reg.execute(ToolCall(id="6", name="read_file", arguments={"path": "mod.py", "start_line": 1, "end_line": 3}))
        assert r5.ok and "1: a = 10" in r5.output

        # Legacy mode (enable_read_dedup=False) never returns dedup stub
        rfs_leg = ReadFileState()
        reg_leg = build_tool_registry(sb, read_file_state=rfs_leg, enable_read_dedup=False)
        rl1 = reg_leg.execute(ToolCall(id="7", name="read_file", arguments={"path": "mod.py"}))
        rl2 = reg_leg.execute(ToolCall(id="8", name="read_file", arguments={"path": "mod.py"}))
        assert rl1.ok and rl2.ok and "[file_unchanged:" not in rl2.output and "1: a = 10" in rl2.output
    finally:
        sb.cleanup()


# ─────────────────────────────────────────────────────────────────────────────
# 5. Autocompact 3x Breaker, L2 Hash Suffix, Active-File Restore, Cache-Break, L1
# ─────────────────────────────────────────────────────────────────────────────
def test_autocompact_3x_breaker_l2_hash_and_active_file_restore(tmp_path: Path):
    # L2: Long IDs with identical 100-char prefix must NOT collide
    long_a = "x" * 105 + "_alpha"
    long_b = "x" * 105 + "_beta"
    id_a = sanitize_artifact_id(long_a)
    id_b = sanitize_artifact_id(long_b)
    assert id_a != id_b
    assert len(id_a) <= 100 and len(id_b) <= 100

    comp = ContextCompactor(
        artifacts_dir=tmp_path / "art",
        transcripts_dir=tmp_path / "tr",
        keep_recent_messages=2,
    )
    art_id, _ = comp.save_artifact("r-l2", long_a, "hello\nworld\n")
    assert "1: hello" in comp.read_artifact("r-l2", art_id)

    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "step1", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "A" * 2000},
        {"role": "assistant", "content": "step2", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c2", "content": "B" * 2000},
        {"role": "assistant", "content": "step3", "tool_calls": [{"id": "c3", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c3", "content": "C" * 500},
    ]

    # Autocompact 3x circuit breaker
    class FailingSummaryLLM(MockLLMClient):
        def summarize(self, system_prompt: str, user_content: str):
            self.summarize_calls += 1
            raise RuntimeError("Upstream 503 during summarize")

    bad_llm = FailingSummaryLLM(responses=[])
    assert MAX_CONSECUTIVE_AUTOCOMPACT_FAILURES == 3
    for i in range(5):
        out_msgs, ev, _u = comp.summary_compact("r-break", i + 1, msgs, bad_llm)
        assert ev is None
        assert out_msgs == msgs
    # Breaker tripped after 3 failures: attempts 4 & 5 did NOT call llm.summarize()!
    assert bad_llm.summarize_calls == 3
    assert comp.is_autocompact_tripped("r-break") is True

    # Post-compaction active-file restore (up to 2 files, <= 2500 chars each) + clear_range_cache()
    rfs = ReadFileState()
    rfs.record_read("old.py", "OLD_ANCHOR = 1\n", start_line=1, end_line=1)
    rfs.record_read("big_active.py", "\n".join(f"line_{i} = '{'z' * 40}'" for i in range(120)), start_line=1, end_line=120)
    rfs.record_read("recent_active.py", "def target_fn():\n    return 42\n", start_line=1, end_line=2)
    assert rfs.is_range_unchanged("recent_active.py", 1, 2, rfs.get("recent_active.py").sha256) is True

    ok_llm = MockLLMClient(responses=[], summary_text="Compact summary.")
    compacted, ev_ok, _ = comp.summary_compact("r-restore", 4, msgs, ok_llm, rf_state=rfs)
    assert ev_ok is not None
    # Range cache was cleared on L3 compaction
    assert rfs.is_range_unchanged("recent_active.py", 1, 2, rfs.get("recent_active.py").sha256) is False
    summary_content = compacted[2]["content"]
    assert "[Active files restored after compaction]" in summary_content
    assert "recent_active.py" in summary_content and "def target_fn():" in summary_content
    assert "big_active.py" in summary_content
    assert "old.py" not in summary_content  # only top 2 most-recently-read files restored
    # Each restored file block stays <= POST_COMPACT_MAX_FILE_CHARS (2500)
    _, restored_section = summary_content.split("[Active files restored after compaction]\n", 1)
    for block in restored_section.split("\n\n--- "):
        assert len(block) <= POST_COMPACT_MAX_FILE_CHARS + 10


def test_kv_cache_hit_drop_detector_and_l1_token_budget_synthetic_results(tmp_path: Path):
    task = load_task(TASK1_DIR)

    # Cache hit drops: 10000 -> 6500 (drop=3500 > 2000 & 35% > 10% => DETECTED)
    # 6500 -> 5800 (drop=700 <= 2000 => ignored)
    # 30000 -> 27600 (drop=2400 > 2000 but 8% <= 10% => ignored)
    llm_cb = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[ToolCall(id="c1", name="list_files", arguments={})],
                usage=TokenUsage(prompt_tokens=12000, completion_tokens=50, cached_prompt_tokens=10000, total_tokens=12050),
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="c2", name="read_file", arguments={"path": "scheduler/intervals.py"})],
                usage=TokenUsage(prompt_tokens=12000, completion_tokens=50, cached_prompt_tokens=6500, total_tokens=12050),
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="c3", name="read_file", arguments={"path": "scheduler/planner.py"})],
                usage=TokenUsage(prompt_tokens=32000, completion_tokens=50, cached_prompt_tokens=30000, total_tokens=32050),
            ),
            LLMResponse(
                text="done",
                tool_calls=[],
                usage=TokenUsage(prompt_tokens=32000, completion_tokens=20, cached_prompt_tokens=27600, total_tokens=32020),
            ),
        ]
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "v3-cb")
        tr = AgentRuntime(llm_cb, max_steps=6, max_tokens=200000, artifacts_dir=tmp_path / "a", transcripts_dir=tmp_path / "t").run(task, sb)
    finally:
        sb.cleanup()

    assert tr.status == RunStatus.COMPLETED
    assert len(tr.cache_break_events) == 1
    assert tr.cache_break_events[0] == {
        "step_index": 2,
        "prev_cached": 10000,
        "cur_cached": 6500,
        "drop_tokens": 3500,
    }

    # Audit #4 L1: token_budget_exceeded appends synthetic unexecuted ToolResult entries
    llm_tok = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[
                    ToolCall(id="tb1", name="list_files", arguments={}),
                    ToolCall(id="tb2", name="read_file", arguments={"path": "scheduler/intervals.py"}),
                ],
                usage=TokenUsage(prompt_tokens=900, completion_tokens=200, total_tokens=1100),
            )
        ]
    )
    sb2 = LocalTempSandbox()
    try:
        sb2.prepare_workspace(task.repo_dir, "v3-l1")
        tr2 = AgentRuntime(llm_tok, max_steps=4, max_tokens=1000, artifacts_dir=tmp_path / "a2", transcripts_dir=tmp_path / "t2").run(task, sb2)
    finally:
        sb2.cleanup()

    assert tr2.status == RunStatus.FAILED
    assert tr2.stop_reason == "token_budget_exceeded"
    assert len(tr2.steps[0].tool_results) == 2
    assert [r.tool_call_id for r in tr2.steps[0].tool_results] == ["tb1", "tb2"]
    assert all((not r.ok) and ("token_budget_exceeded" in (r.error or "")) for r in tr2.steps[0].tool_results)


# ─────────────────────────────────────────────────────────────────────────────
# 6. Dynamic Cost-Aware Router (ComplexityRouter)
# ─────────────────────────────────────────────────────────────────────────────
def test_complexity_router_modes_and_exclusions(tmp_path: Path):
    # Small repo: 2 source files, <= 120 LOC (plus large tests/ and .venv/ that MUST be ignored)
    small = tmp_path / "small"
    (small / "tests").mkdir(parents=True)
    (small / ".venv").mkdir(parents=True)
    (small / "a.py").write_text("x = 1\n" * 20, encoding="utf-8")
    (small / "b.py").write_text("y = 2\n" * 20, encoding="utf-8")
    (small / "tests" / "test_big.py").write_text("assert True\n" * 1000, encoding="utf-8")
    (small / ".venv" / "dep.py").write_text("z = 3\n" * 1000, encoding="utf-8")

    mode_s, reason_s = ComplexityRouter.select_mode(small, "Fix off-by-one bug in a.py")
    assert mode_s == "oneshot"
    assert "2 source files" in reason_s

    # Same small repo with refactor/architecture prompt -> text (NOT explore, avoiding subagent cold-start)
    mode_ref, _ = ComplexityRouter.select_mode(small, "Refactor the architecture across modules")
    assert mode_ref == "text"

    # Medium repo (e.g., 6 files, ~720 LOC like longhorizon) -> text (NOT explore!)
    lh_like = tmp_path / "lh_like"
    lh_like.mkdir()
    for i in range(6):
        (lh_like / f"m{i}.py").write_text(f"v = {i}\n" * 120, encoding="utf-8")
    mode_lh, _ = ComplexityRouter.select_mode(lh_like, "Fix bug across scheduler")
    assert mode_lh == "text"

    # Large single Python module (>= 450 LOC, e.g., boltons/ioutils.py) -> ast
    big_mod = tmp_path / "big_mod"
    big_mod.mkdir()
    (big_mod / "ioutils.py").write_text("x = 1\n" * 500, encoding="utf-8")
    mode_ast, reason_ast = ComplexityRouter.select_mode(big_mod, "Fix seek bug")
    assert mode_ast == "ast"
    assert "max_py_loc=500>=450" in reason_ast

    # Large repo by total LOC (>= 1200 LOC, < 2500 LOC) -> ast
    mid_big = tmp_path / "mid_big"
    mid_big.mkdir()
    for i in range(5):
        (mid_big / f"mod{i}.py").write_text("a = 1\n" * 260, encoding="utf-8")
    mode_mid_big, _ = ComplexityRouter.select_mode(mid_big, "Fix bug")
    assert mode_mid_big == "ast"

    # Very large repo by file count (>= 15 files) -> explore
    many = tmp_path / "many"
    many.mkdir()
    for i in range(15):
        (many / f"f{i}.py").write_text("pass\n" * 10, encoding="utf-8")
    mode_many, _ = ComplexityRouter.select_mode(many, "Fix bug")
    assert mode_many == "explore"

    # Cross-module prompt on mid-large repo (>= 8 files) -> explore
    eight = tmp_path / "eight"
    eight.mkdir()
    for i in range(8):
        (eight / f"e{i}.py").write_text("pass\n" * 10, encoding="utf-8")
    mode_cross, _ = ComplexityRouter.select_mode(eight, "Refactor architecture across modules")
    assert mode_cross == "explore"

    # Very large repo by total LOC (>= 2500 LOC) -> explore
    monolith = tmp_path / "monolith"
    monolith.mkdir()
    (monolith / "huge.py").write_text("x = 1\n" * 2600, encoding="utf-8")
    mode_mono, _ = ComplexityRouter.select_mode(monolith, "Fix bug")
    assert mode_mono == "explore"


# ─────────────────────────────────────────────────────────────────────────────
# 7. Audit #4 M1 (Distributed HITL), L5 (Memory Eviction), L4 (MCP), M3, M15
# ─────────────────────────────────────────────────────────────────────────────
def test_m1_dual_manager_cross_worker_hitl_and_l5_memory_eviction(tmp_path: Path):
    # Test L5 bounded eviction on InMemoryEventBus
    ev_bus = InMemoryEventBus(max_runs=3, max_approvals=3, ttl_sec=3600.0)
    for i in range(6):
        rid = f"r-{i}"
        ev_bus.publish(rid, {"type": "run_started"})
        ev_bus.publish(rid, {"type": "stream_end"})
        ev_bus.register_approval(f"ap-{i}", run_id=rid, metadata={"approval_id": f"ap-{i}"})
        ev_bus.resolve_approval(f"ap-{i}", ApprovalDecision(approved=True), run_id=rid)
    assert len(ev_bus._events) <= 3
    assert len(ev_bus._approval_done) <= 3

    # Test M1: TWO separate RunManagers sharing a single EventBus (simulating 2 FastAPI workers).
    # Worker A runs the job; Worker B has empty _live_runs and resolves approval via shared EventBus!
    shared_bus = InMemoryEventBus()
    # Use RedisEventBus if local Redis is reachable to test the real atomic Lua script end-to-end too!
    redis_bus = None
    try:
        redis_bus = RedisEventBus("redis://127.0.0.1:6379/0")
    except Exception:
        redis_bus = None

    active_bus = redis_bus if redis_bus is not None else shared_bus
    db_path = tmp_path / "shared.db"
    runs_dir = tmp_path / "runs"
    cfg = Settings(db_path=db_path, runs_dir=runs_dir, sandbox_backend="local_temp", openai_api_key="")
    store_a = SqliteTraceRepository(db_path, runs_dir)
    store_b = SqliteTraceRepository(db_path, runs_dir)
    tasks_dir = ROOT / "benchmarks" / "tasks"

    mgr_a = RunManager(cfg, store_a, tasks_dir, event_bus=active_bus)
    mgr_b = RunManager(cfg, store_b, tasks_dir, event_bus=active_bus)
    try:
        run_id, dedup = mgr_a.start_run("task_01_interval_scheduler", "mock_honest", require_approval=True)
        assert dedup is False
        # Worker B does NOT have run_id in local _live_runs!
        assert mgr_b.get_live_state(run_id) is None

        resolved_count = 0
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            pending = active_bus.get_pending_approval(run_id)
            if pending is not None:
                aid = pending["approval_id"]
                # Missing approval_id -> ValueError (HTTP 400)
                with pytest.raises(ValueError, match="approval_id is required"):
                    mgr_b.resolve_approval(run_id, ApprovalDecision(approved=True), approval_id=None)
                # Wrong approval_id -> RuntimeError (HTTP 409)
                with pytest.raises(RuntimeError, match="mismatch"):
                    mgr_b.resolve_approval(run_id, ApprovalDecision(approved=True), approval_id="bad-id")
                # Cross-worker approve via Worker B succeeds atomically!
                res = mgr_b.resolve_approval(run_id, ApprovalDecision(approved=True, note="from-worker-b"), approval_id=aid)
                assert res["approval_id"] == aid
                resolved_count += 1
                # Second resolve for same approval_id MUST fail (either KeyError or RuntimeError)
                with pytest.raises((KeyError, RuntimeError)):
                    mgr_b.resolve_approval(run_id, ApprovalDecision(approved=True), approval_id=aid)
            st = mgr_a.get_live_state(run_id)
            if st is not None and st.finished:
                break
            time.sleep(0.05)

        assert resolved_count == 2
        st_final = mgr_a.get_live_state(run_id)
        assert st_final is not None and st_final.trace is not None
        assert st_final.trace.status == RunStatus.COMPLETED
    finally:
        mgr_a.shutdown()
        mgr_b.shutdown()
        if redis_bus is not None:
            redis_bus.close()


def test_m1_redis_lua_script_atomic_contract_with_fake_redis():
    """Unit-test RedisEventBus Lua atomic resolution even when live Redis is offline."""
    from tracecode.server.event_bus import _RESOLVE_APPROVAL_LUA

    assert "EXISTS" in _RESOLVE_APPROVAL_LUA
    assert "RPUSH" in _RESOLVE_APPROVAL_LUA
    assert "EXPIRE" in _RESOLVE_APPROVAL_LUA
    assert "DEL" in _RESOLVE_APPROVAL_LUA

    # Build a fake Redis client simulating atomic Lua execution + pending metadata keys
    kv: dict[str, str] = {}
    lists: dict[str, list[str]] = {}

    class FakePipe:
        def __init__(self):
            self.ops = []

        def set(self, k, v, ex=None):
            self.ops.append((k, v))

        def execute(self):
            for k, v in self.ops:
                kv[k] = v

    class FakeRedis:
        def ping(self):
            return True

        def pipeline(self):
            return FakePipe()

        def get(self, k):
            return kv.get(k)

        def delete(self, k):
            kv.pop(k, None)

        def register_script(self, script_src):
            def _run(keys, args):
                if "RPUSH" in script_src:
                    done_k, list_k, pending_k, meta_k = keys
                    dec_json, _ttl, aid, has_run = args
                    if done_k in kv:
                        return 0
                    if has_run == "1" and pending_k in kv:
                        obj = json.loads(kv[pending_k])
                        if obj.get("approval_id") == aid:
                            kv.pop(pending_k, None)
                    kv.pop(meta_k, None)
                    kv[done_k] = "1"
                    lists.setdefault(list_k, []).append(dec_json)
                    return 1
                else:
                    (pending_k,) = keys
                    (aid,) = args
                    if pending_k in kv:
                        if not aid or json.loads(kv[pending_k]).get("approval_id") == aid:
                            kv.pop(pending_k, None)
                            return 1
                    return 0
            return _run

        def blpop(self, k, timeout=1):
            arr = lists.get(k)
            if arr:
                return (k, arr.pop(0))
            return None

    bus = RedisEventBus.__new__(RedisEventBus)
    bus.redis_url = "redis://fake"
    bus.maxlen = 100
    bus.ttl_sec = 3600
    bus._client = FakeRedis()
    bus._resolve_lua = bus._client.register_script(_RESOLVE_APPROVAL_LUA)
    from tracecode.server.event_bus import _CLEAR_PENDING_LUA
    bus._clear_pending_lua = bus._client.register_script(_CLEAR_PENDING_LUA)

    bus.register_approval("ap-1", run_id="run-x", metadata={"approval_id": "ap-1", "run_id": "run-x"})
    assert bus.get_pending_approval("run-x")["approval_id"] == "ap-1"
    assert "tracecode:approval_meta:ap-1" in kv

    assert bus.resolve_approval("ap-1", ApprovalDecision(approved=True, note="ok"), run_id="run-x") is True
    assert bus.resolve_approval("ap-1", ApprovalDecision(approved=False, note="dup"), run_id="run-x") is False
    assert bus.get_pending_approval("run-x") is None
    assert "tracecode:approval_meta:ap-1" not in kv
    dec = bus.wait_approval("ap-1", timeout_sec=1.0)
    assert dec is not None and dec.approved is True


def test_m3_idempotency_session_hash_release_and_no_blind_duplicate(tmp_path: Path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("x = 1\n", encoding="utf-8")

    cfg = Settings(db_path=tmp_path / "m3.db", runs_dir=tmp_path / "runs", sandbox_backend="local_temp", openai_api_key="")
    app = create_app(settings=cfg, results_dir=tmp_path / "nr", demo_dir=tmp_path / "nd", real_demo_dir=tmp_path / "nrd")

    with TestClient(app) as client:
        p = client.post("/api/projects", json={"root_path": str(proj), "name": "M3Proj"}).json()
        pid = p["project_id"]

        # Same client_request_id with DIFFERENT session_id -> HTTP 409 Conflict!
        r1 = client.post(
            "/api/workspace/runs",
            json={"project_id": pid, "prompt": "Check app", "mode": "mock_honest", "session_id": "sess-A", "client_request_id": "ws-key-1"},
        )
        assert r1.status_code == 201
        r2 = client.post(
            "/api/workspace/runs",
            json={"project_id": pid, "prompt": "Check app", "mode": "mock_honest", "session_id": "sess-B", "client_request_id": "ws-key-1"},
        )
        assert r2.status_code == 409

        # Spawn failure releases reservation so subsequent retry can succeed!
        mgr = app.state.manager
        orig_spawn = mgr._spawn_worker

        def _boom(**kwargs):
            raise RuntimeError("Simulated spawn failure")

        mgr._spawn_worker = _boom
        r_fail = client.post(
            "/api/workspace/runs",
            json={"project_id": pid, "prompt": "Check app", "mode": "mock_honest", "client_request_id": "ws-key-retry"},
        )
        assert r_fail.status_code == 503
        # Restore spawn -> same client_request_id MUST succeed (201), not stuck as duplicate/conflict!
        mgr._spawn_worker = orig_spawn
        r_ok = client.post(
            "/api/workspace/runs",
            json={"project_id": pid, "prompt": "Check app", "mode": "mock_honest", "client_request_id": "ws-key-retry"},
        )
        assert r_ok.status_code == 201

    # SQLite legacy run row without reservation row MUST return conflict (no blind duplicate!)
    repo = SqliteTraceRepository(tmp_path / "m3_legacy.db", tmp_path / "runs2")
    repo.save_trace(
        RunTrace(run_id="legacy-r1", task_id="t1", mode="text", model="m", sandbox_backend="local_temp"),
        client_request_id="legacy-key-1",
    )
    st, rid = repo.reserve_client_request_id("legacy-key-1", "some-hash", "new-r2")
    assert st == "conflict" and rid == "legacy-r1"


def test_l4_mcp_stderr_drain_and_liveness_and_m15_frozen_sidecar(tmp_path: Path, monkeypatch):
    # L4: Subprocess writes stderr and then exits -> stderr drained without deadlock, is_alive() -> False
    crash_script = tmp_path / "flaky_mcp.py"
    crash_script.write_text(
        "import json, sys\n"
        "for i in range(40):\n"
        "    sys.stderr.write(f'noisy log line {i}\\n')\n"
        "sys.stderr.flush()\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'capabilities':{}}})+'\\n'); sys.stdout.flush()\n"
        "    elif req.get('method') == 'tools/list':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':{'tools':[]}})+'\\n'); sys.stdout.flush()\n"
        "        break\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    mgr = McpManager(request_timeout_sec=5.0)
    try:
        ok = mgr.connect_server("flaky", sys.executable, [str(crash_script)])
        assert ok is True
        # Wait briefly for child to exit after tools/list
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and mgr._connections["flaky"].is_alive():
            time.sleep(0.05)
        assert mgr._connections["flaky"].is_alive() is False
        st = mgr.get_status()
        assert st["connected_count"] == 0
        assert st["degraded_count"] == 1
        assert st["servers"][0]["name"] == "flaky"
        assert st["servers"][0]["status"] == "degraded"
    finally:
        mgr.close_all()

    # M15: --run-mcp-server repo_intel CLI subcommand works over real stdio JSON-RPC
    mgr2 = McpManager(request_timeout_sec=10.0)
    try:
        start_script = str(ROOT / "scripts" / "start_server.py")
        ok2 = mgr2.connect_server("repo_intel", sys.executable, [start_script, "--run-mcp-server", "repo_intel"])
        assert ok2 is True
        assert mgr2.get_status()["connected_count"] == 1
        defs = mgr2.get_tool_defs()
        assert any(d.name == "mcp__repo_intel__project_outline" for d in defs)
    finally:
        mgr2.close_all()

    # M15: Frozen sidecar rewrites [sys.executable, "...repo_intel_server.py"] -> [sys.executable, "--run-mcp-server", "repo_intel"]
    captured_argv: list[list[str]] = []

    class DummyProc:
        def __init__(self, argv, **_kw):
            captured_argv.append(list(argv))
            self.stdin = None
            self.stdout = iter([])
            self.stderr = iter([])

        def poll(self):
            return 0

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(subprocess, "Popen", DummyProc)
    conn = StdioMcpConnection("repo_intel", "${PYTHON}", ["tracecode/mcp/repo_intel_server.py"])
    conn.connect()
    assert captured_argv == [[sys.executable, "--run-mcp-server", "repo_intel"]]

    # M15: build_sidecar.py bundles tracecode_mcp.json and hidden-import repo_intel_server
    build_src = (ROOT / "desktop" / "build_sidecar.py").read_text(encoding="utf-8")
    assert "tracecode_mcp.json" in build_src
    assert "--add-data" in build_src
    assert "tracecode.mcp.repo_intel_server" in build_src


# ─────────────────────────────────────────────────────────────────────────────
# 8. V3 Workbench APIs (tree, file, sessions, turns, compact, dual-frontend)
# ─────────────────────────────────────────────────────────────────────────────
def test_v3_workbench_apis_and_dual_frontend_serving(tmp_path: Path):
    # Create a mini git project with normal files + excluded secrets
    proj = tmp_path / "wb_proj"
    (proj / "src").mkdir(parents=True)
    (proj / ".venv").mkdir(parents=True)
    (proj / "src" / "main.py").write_text("def hello():\n    return 'hi'\n\n# line 4\n", encoding="utf-8", newline="\n")
    (proj / ".env").write_text("SECRET_KEY=do_not_expose\n", encoding="utf-8")
    (proj / ".venv" / "hidden.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(proj), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(proj), "config", "user.email", "t@t.local"], check=True)
    subprocess.run(["git", "-C", str(proj), "config", "user.name", "T"], check=True)
    subprocess.run(["git", "-C", str(proj), "add", "src/main.py"], check=True)
    subprocess.run(["git", "-C", str(proj), "commit", "-q", "-m", "init"], check=True)

    wb_dist = tmp_path / "wb_dist"
    wb_dist.mkdir()
    (wb_dist / "index.html").write_text("<html><body>WORKBENCH_V3</body></html>", encoding="utf-8")
    con_dist = tmp_path / "con_dist"
    con_dist.mkdir()
    (con_dist / "index.html").write_text("<html><body>CONSOLE_V2</body></html>", encoding="utf-8")

    cfg = Settings(
        db_path=tmp_path / "wb.db",
        runs_dir=tmp_path / "runs",
        artifacts_dir=tmp_path / "art",
        transcripts_dir=tmp_path / "tr",
        sandbox_backend="local_temp",
        openai_api_key="",
    )
    app = create_app(
        settings=cfg,
        results_dir=tmp_path / "nr",
        demo_dir=tmp_path / "nd",
        real_demo_dir=tmp_path / "nrd",
        static_dir=con_dist,
        workbench_static_dir=wb_dist,
    )

    with TestClient(app) as client:
        # Version 3.3.0 & dual-frontend serving
        h = client.get("/api/health").json()
        assert h["version"] == "3.3.0"
        assert "WORKBENCH_V3" in client.get("/").text
        assert "WORKBENCH_V3" in client.get("/workbench").text
        assert "CONSOLE_V2" in client.get("/console").text
        assert "CONSOLE_V2" in client.get("/console/ablation").text

        # CORS allows 5174 and tauri.localhost
        preflight = client.options(
            "/api/health",
            headers={"Origin": "http://localhost:5174", "Access-Control-Request-Method": "GET"},
        )
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5174"

        # Register project
        reg = client.post("/api/projects", json={"root_path": str(proj), "name": "WBTest"})
        assert reg.status_code == 201
        pid = reg.json()["project_id"]

        # GET /api/projects/{id}/tree
        tree = client.get(f"/api/projects/{pid}/tree?max_entries=100")
        assert tree.status_code == 200
        td = tree.json()
        assert td["is_git"] is True
        assert td["git_branch"] != ""
        entry_paths = {e["path"] for e in td["entries"]}
        assert "src/main.py" in entry_paths
        assert ".env" not in entry_paths
        assert ".venv/hidden.py" not in entry_paths

        # GET /api/projects/{id}/file
        f_ok = client.get(f"/api/projects/{pid}/file", params={"path": "src/main.py", "start_line": 1, "end_line": 2})
        assert f_ok.status_code == 200
        fd = f_ok.json()
        assert fd["total_lines"] == 4
        assert fd["end_line"] == 2
        assert "def hello():" in fd["content"]

        # Reject secrets & path traversal
        assert client.get(f"/api/projects/{pid}/file", params={"path": ".env"}).status_code == 403
        assert client.get(f"/api/projects/{pid}/file", params={"path": "../wb.db"}).status_code == 400

        # Multi-turn workspace runs with mode="mock_honest" & goal_judge=False
        r1 = client.post(
            "/api/workspace/runs",
            json={"project_id": pid, "prompt": "Turn 1 inspect", "mode": "mock_honest", "goal_judge": False},
        )
        assert r1.status_code == 201
        rid1 = r1.json()["run_id"]
        deadline = time.monotonic() + 20.0
        sess_id = None
        while time.monotonic() < deadline:
            d1 = client.get(f"/api/runs/{rid1}").json()
            if not d1["is_live"]:
                sess_id = d1["trace"]["session_id"]
                assert d1["trace"]["status"] == "completed"
                break
            time.sleep(0.05)
        assert sess_id is not None

        # Follow-up turn 2 in the same session
        r2 = client.post(
            "/api/workspace/runs",
            json={
                "project_id": pid,
                "prompt": "Turn 2 follow up",
                "mode": "mock_honest",
                "follow_up_from_run_id": rid1,
            },
        )
        assert r2.status_code == 201
        rid2 = r2.json()["run_id"]
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            d2 = client.get(f"/api/runs/{rid2}").json()
            if not d2["is_live"]:
                assert d2["trace"]["session_id"] == sess_id
                break
            time.sleep(0.05)

        # GET /api/projects/{id}/sessions
        sessions = client.get(f"/api/projects/{pid}/sessions").json()
        assert len(sessions) == 1
        assert sessions[0]["session_id"] == sess_id
        assert sessions[0]["turn_count"] == 2
        assert sessions[0]["latest_run_id"] == rid2

        # GET /api/sessions/{session_id}/turns
        turns = client.get(f"/api/sessions/{sess_id}/turns").json()
        assert len(turns) == 2
        assert turns[0]["trace"]["run_id"] == rid1
        assert turns[1]["trace"]["run_id"] == rid2

        # POST /api/runs/{run_id}/compact on a checkpoint with large tool history
        big_msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "task"},
            {"role": "assistant", "content": "a1", "tool_calls": [{"id": "x1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "x1", "content": "Z" * 3000},
            {"role": "assistant", "content": "a2", "tool_calls": [{"id": "x2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "x2", "content": "Y" * 3000},
            {"role": "assistant", "content": "a3", "tool_calls": [{"id": "x3", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "x3", "content": "W" * 400},
        ]
        app.state.store.save_checkpoint(rid1, 9, {"messages": big_msgs, "patch_diff": ""})
        comp_resp = client.post(f"/api/runs/{rid1}/compact")
        assert comp_resp.status_code == 200
        cd = comp_resp.json()
        assert cd["run_id"] == rid1
        assert cd["chars_after"] < cd["chars_before"]
        assert cd["level"] in {"L3_summary", "L2_micro"}

    # Fallback check: when workbench-web/dist does NOT exist, / falls back to web/dist
    app_fallback = create_app(
        settings=cfg,
        results_dir=tmp_path / "nr",
        demo_dir=tmp_path / "nd",
        real_demo_dir=tmp_path / "nrd",
        static_dir=con_dist,
        workbench_static_dir=tmp_path / "nonexistent_wb_dist",
    )
    with TestClient(app_fallback) as client_fb:
        assert "CONSOLE_V2" in client_fb.get("/").text
        assert "CONSOLE_V2" in client_fb.get("/console").text


def test_audit5_explore_usage_propagation_and_l1_exit_line_and_auto_workspace(tmp_path: Path):
    # H-V3-2: explore_codebase subagent token usage & llm_ms must roll up into parent trace.total_usage
    task = TaskSpec(
        task_id="audit5_hv32",
        title="Audit5 explore usage",
        description="Explore and summarize.",
        repo_dir=str(TASK1_DIR / "repo"),
        visible_tests=[],
        hidden_tests_dir="",
    )

    class TwoTierMockLLM(MockLLMClient):
        def __init__(self) -> None:
            super().__init__(responses=[])
            self._parent_turn = 0
            self._sub_turn = 0

        def generate(self, messages, tools, *, on_text_delta=None):
            sys_txt = str(messages[0].get("content") or "") if messages else ""
            if "isolated read-only codebase exploration subagent" in sys_txt:
                self._sub_turn += 1
                time.sleep(0.02)
                if self._sub_turn == 1:
                    return LLMResponse(
                        text="Found intervals.py.",
                        tool_calls=[],
                        usage=TokenUsage(prompt_tokens=300, completion_tokens=50, total_tokens=350),
                        latency_ms=120,
                    )
                return LLMResponse(text="done", tool_calls=[], usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15), latency_ms=10)
            self._parent_turn += 1
            if self._parent_turn == 1:
                return LLMResponse(
                    text="Delegating exploration.",
                    tool_calls=[ToolCall(id="exp1", name="explore_codebase", arguments={"query": "Find overlap logic"})],
                    usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
                    latency_ms=50,
                )
            return LLMResponse(
                text="Finished.",
                tool_calls=[],
                usage=TokenUsage(prompt_tokens=200, completion_tokens=30, total_tokens=230),
                latency_ms=60,
            )

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "audit5-hv32")
        tr = AgentRuntime(
            TwoTierMockLLM(),
            max_steps=4,
            max_tokens=10000,
            enable_explore_subagent=True,
            artifacts_dir=tmp_path / "art",
            transcripts_dir=tmp_path / "tr",
        ).run(task, sb)
    finally:
        sb.cleanup()

    # Parent: 120 + 230 = 350; Subagent: 350 -> Total MUST be 700 tokens, wall-clock llm_ms >= 15
    assert tr.total_usage.total_tokens == 700
    assert tr.total_usage.prompt_tokens == 600
    assert tr.total_usage.completion_tokens == 100
    assert tr.total_llm_ms >= 15

    # M-V3-3: L1 offload preserves [EXIT=0 ...] on line 1 above <persisted-output>
    comp = ContextCompactor(artifacts_dir=tmp_path / "art2", transcripts_dir=tmp_path / "tr2")
    reg = ToolRegistry(max_output_chars=500, offload_large_outputs=True, compactor=comp, run_id="audit5-mv33")
    reg.register(
        ToolDef(
            name="run_tests",
            description="fake test runner",
            parameters={"type": "object", "properties": {}},
            handler=lambda _a: "[EXIT=0 duration=12ms]\n" + ("passed line\n" * 120),
        )
    )
    out = reg.execute(ToolCall(id="rt1", name="run_tests", arguments={}))
    assert out.ok
    assert out.output.startswith("[EXIT=0 duration=12ms]\n")
    assert "<persisted-output " in out.output

    # M-V3-6: _route_auto with allow_oneshot=False never chooses oneshot on compact repo
    from tracecode.server.manager import _route_auto

    compact = tmp_path / "compact_repo"
    compact.mkdir()
    (compact / "main.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    mode_ws, reason_ws = _route_auto(str(compact), "fix bug", "accept_edits", False, False, allow_oneshot=False)
    assert mode_ws == "text"
    assert "workspace runs" in reason_ws

    # Empty repo never chooses oneshot even when allow_oneshot=True
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    mode_empty, _ = _route_auto(str(empty_repo), "init project", "accept_edits", False, False, allow_oneshot=True)
    assert mode_empty == "text"


def test_v31_lv32_restore_never_enlarges_and_lv36_plan_skips_goal_judge(tmp_path: Path):
    # L-V3-2: summary_compact drops active-file restore block if restoring would exceed `before` size
    comp = ContextCompactor(artifacts_dir=tmp_path / "la", transcripts_dir=tmp_path / "lt", keep_recent_messages=2)
    rfs = ReadFileState()
    rfs.record_read("big_active.py", "line_content = 'abcdefghij'\n" * 400)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "content": "a1", "tool_calls": [{"id": "t1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t1", "content": "X" * 1800},
        {"role": "assistant", "content": "a2", "tool_calls": [{"id": "t2", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "t2", "content": "Y" * 200},
    ]
    llm_ok = MockLLMClient(responses=[], summary_text="Tiny summary.")
    out_msgs, ev, _ = comp.summary_compact("lv32-test", 3, msgs, llm_ok, rf_state=rfs)
    assert ev is not None
    assert ev.chars_after < ev.chars_before
    assert "[Active files restored after compaction]" not in out_msgs[2]["content"]

    # L-V3-6: plan_readonly skips /goal LLM Stop Judge
    class CountingJudgeLLM(MockLLMClient):
        def __init__(self) -> None:
            super().__init__(responses=[LLMResponse(text="Plan ready.", tool_calls=[])])
            self.judge_calls = 0

        def generate(self, messages, tools, *, on_text_delta=None):
            if not tools and messages and "completion" in str(messages[0].get("content", "")).lower():
                self.judge_calls += 1
            return super().generate(messages, tools, on_text_delta=on_text_delta)

    j_llm = CountingJudgeLLM()
    task = TaskSpec(
        task_id="lv36_plan",
        title="Plan only",
        description="Analyze repo only.",
        repo_dir=str(TASK1_DIR / "repo"),
        visible_tests=[],
        hidden_tests_dir="",
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "lv36-plan")
        tr = AgentRuntime(
            j_llm,
            max_steps=4,
            permission_mode="plan_readonly",
            goal_judge=True,
            artifacts_dir=tmp_path / "pa",
            transcripts_dir=tmp_path / "pt",
        ).run(task, sb)
    finally:
        sb.cleanup()
    assert tr.status == RunStatus.COMPLETED
    assert j_llm.judge_calls == 0
    assert tr.goal_judge_events == []
