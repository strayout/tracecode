from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from tracecode.llm.base import BaseLLMClient, LLMResponse
from tracecode.mcp.client import McpManager
from tracecode.models import RunStatus, TaskSpec, TokenUsage, ToolCall, ToolResult
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.permissions import PermissionEngine
from tracecode.runtime.router import ComplexityRouter, EscalationTracker
from tracecode.storage.sqlite_repo import SqliteTraceRepository
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.tools import ToolRegistry, build_tool_registry

SERVER_SCRIPT = str(Path(__file__).resolve().parent.parent / "tracecode" / "mcp" / "repo_intel_server.py")


def test_find_references_ast_aliases_pickle_contracts_and_no_comment_noise(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "pkg" / "core.py").write_text(
        "# _rebuild_range mentioned in comment must be ignored\n"
        "DOC = '_rebuild_range in string literal must be ignored'\n\n"
        "def _rebuild_range(cls, lo, hi):\n"
        "    return cls(lo, hi)\n\n"
        "class BaseRange:\n"
        "    def __init__(self, lo: int, hi: int) -> None:\n"
        "        self.lo = lo\n"
        "        self.hi = hi\n\n"
        "    def span(self) -> int:\n"
        "        return self.hi - self.lo\n\n"
        "    def __reduce_ex__(self, protocol: int):\n"
        "        return (_rebuild_range, (type(self), self.lo, self.hi))\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "consumer.py").write_text(
        "from pkg.core import BaseRange, _rebuild_range as rebuild_alias\n\n"
        "class SubRange(BaseRange):\n"
        "    def clone_via_helper(self):\n"
        "        return rebuild_alias(SubRange, self.lo, self.hi)\n\n"
        "def measure(r: BaseRange) -> int:\n"
        "    return r.span()\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_core.py").write_text(
        "from pkg.core import _rebuild_range, BaseRange\n\n"
        "def test_rebuild():\n"
        "    r = _rebuild_range(BaseRange, 1, 5)\n"
        "    assert r.span() == 4\n",
        encoding="utf-8",
    )

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(repo, "v34-refs")
        reg = build_tool_registry(sb, enable_ast=True)

        # 1. Serialization contract + aliased cross-file call detected; comments/strings/tests skipped
        out = reg.execute(ToolCall(id="r1", name="find_references", arguments={"symbol": "_rebuild_range"}))
        assert out.ok, out.error
        assert "pickle_contract in BaseRange.__reduce_ex__" in out.output
        assert "pkg/consumer.py:1 [import in <module>]" in out.output
        assert "pkg/consumer.py:5 [call in SubRange.clone_via_helper]" in out.output
        assert "pkg/core.py:1 " not in out.output
        assert "pkg/core.py:2 " not in out.output
        assert "tests/test_core.py" not in out.output

        # 2. include_tests=True includes test references
        out_tests = reg.execute(
            ToolCall(
                id="r2",
                name="find_references",
                arguments={"symbol": "_rebuild_range", "include_tests": True},
            )
        )
        assert out_tests.ok
        assert "tests/test_core.py:4 [call in test_rebuild]" in out_tests.output

        # 3. Subclass inheritance & type annotations detected for BaseRange
        out_cls = reg.execute(ToolCall(id="r3", name="find_references", arguments={"symbol": "BaseRange"}))
        assert out_cls.ok
        assert "pkg/consumer.py:3 [inherit in <module>]" in out_cls.output
        assert "pkg/consumer.py:7 [ref in measure]" in out_cls.output

        # 4. Qualified Class.method lookup resolves instance method call r.span()
        out_qual = reg.execute(ToolCall(id="r4", name="find_references", arguments={"symbol": "BaseRange.span"}))
        assert out_qual.ok
        assert "pkg/consumer.py:8 [call in measure]" in out_qual.output
    finally:
        sb.cleanup()

    pe = PermissionEngine(mode="plan_readonly", has_approval_callback=True)
    assert pe.evaluate(ToolCall(id="p1", name="find_references", arguments={"symbol": "BaseRange", "path": "."})).action == "allow"


def test_mcp_repo_intel_sandbox_view_alignment_and_anti_spoofing(tmp_path: Path, monkeypatch):
    host_repo = tmp_path / "host_repo"
    host_repo.mkdir()
    (host_repo / "calc.py").write_text("def legacy_fn(x):\n    return x + 1\n", encoding="utf-8")

    # Even when TRACECODE_MCP_ALLOWED_ROOTS is unset, host-bound sandbox snapshot works safely,
    # while unbound direct calls cannot spoof `_sandbox_files` and still fail closed!
    monkeypatch.delenv("TRACECODE_MCP_ALLOWED_ROOTS", raising=False)
    mgr = McpManager(request_timeout_sec=10.0)
    sb = LocalTempSandbox()
    try:
        assert mgr.connect_server("repo_intel", sys.executable, [SERVER_SCRIPT]) is True
        sb.prepare_workspace(host_repo, "v34-mcp-sb")

        # Edit ONLY inside the isolated sandbox (host_repo still has only legacy_fn)
        sb.write_file(
            "calc.py",
            "def fresh_sandbox_fn(x):\n    return x * 10\n\n"
            "def caller(v):\n    return fresh_sandbox_fn(v)\n",
        )
        assert "fresh_sandbox_fn" not in (host_repo / "calc.py").read_text(encoding="utf-8")

        bound_defs = mgr.get_tool_defs(sandbox=sb)
        reg_bound = ToolRegistry()
        for d in bound_defs:
            reg_bound.register(d)

        # Schema adapted: repo_dir is NOT required for sandbox-bound tools
        sym_def = reg_bound.get("mcp__repo_intel__search_symbols")
        assert sym_def is not None
        assert "repo_dir" not in (sym_def.parameters.get("required") or [])
        assert "repo_dir" not in (sym_def.parameters.get("properties") or {})

        # MCP sees live post-edit sandbox symbols and cross-file references!
        sym_res = reg_bound.execute(
            ToolCall(id="m1", name="mcp__repo_intel__search_symbols", arguments={"query": "fresh_sandbox"})
        )
        assert sym_res.ok, sym_res.error
        assert "fresh_sandbox_fn" in sym_res.output
        assert "legacy_fn" not in sym_res.output

        ref_res = reg_bound.execute(
            ToolCall(id="m2", name="mcp__repo_intel__find_references", arguments={"symbol": "fresh_sandbox_fn"})
        )
        assert ref_res.ok, ref_res.error
        assert "calc.py:5 [call in caller]" in ref_res.output

        sb.write_file("user.py", "from calc import fresh_sandbox_fn as f\nresult = f(1)\n")
        graph = reg_bound.execute(ToolCall(id="map", name="mcp__repo_intel__repo_map", arguments={
            "repo_dir": str(host_repo), "_sandbox_files": {"fake.py": "pass"}
        }))
        assert "user.py | imports: calc | calls: calc.fresh_sandbox_fn@2" in graph.output
        assert "fake.py" not in graph.output
        native = build_tool_registry(sb, enable_ast=True)
        assert native.execute(ToolCall(id="native", name="repo_map")).output == graph.output
        assert not native.execute(ToolCall(id="escape", name="repo_map", arguments={"path": ".."})).ok
        static = build_tool_registry(sb, enable_ast=True, enable_reference_tools=False)
        assert static.get("search_ast") and not static.get("find_references") and not static.get("repo_map")

        # Anti-spoofing: unbound tool definitions strip caller-supplied `_sandbox_files` and fail closed
        unbound_defs = mgr.get_tool_defs(sandbox=None)
        reg_unbound = ToolRegistry()
        for d in unbound_defs:
            reg_unbound.register(d)
        spoof = reg_unbound.execute(
            ToolCall(
                id="m3",
                name="mcp__repo_intel__search_symbols",
                arguments={
                    "repo_dir": str(host_repo),
                    "query": "spoofed",
                    "_sandbox_files": {"evil.py": "def spoofed(): pass\n"},
                },
            )
        )
        assert not spoof.ok
        assert "TRACECODE_MCP_ALLOWED_ROOTS" in (spoof.error or spoof.output)
    finally:
        sb.cleanup()
        mgr.close_all()


def test_dynamic_prior_and_runtime_friction_escalation(tmp_path: Path):
    # 1. Single-file monolith (2,600 LOC, 1 file) avoids upfront subagent tax under dynamic prior
    mono = tmp_path / "mono"
    mono.mkdir()
    (mono / "big.py").write_text("x = 1\n" * 2600, encoding="utf-8")
    dyn_mode, dyn_reason = ComplexityRouter.select_dynamic_initial_mode(mono, "Fix parsing edge case")
    assert dyn_mode == "ast"
    assert "subagent gated on friction" in dyn_reason

    # 2. Runtime friction escalation: `text` -> `ast` (after 2 search misses) -> `explore` (after 2 post-edit test failures)
    repo = tmp_path / "app_repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "service.py").write_text("def compute(x):\n    return x - 1\n", encoding="utf-8")
    (repo / "tests" / "test_service.py").write_text(
        "from service import compute\n\ndef test_compute():\n    assert compute(3) == 4\n",
        encoding="utf-8",
    )

    seen_schemas_by_turn: list[set[str]] = []

    class EscalationProbeLLM(BaseLLMClient):
        model_name = "probe-v34"

        def generate(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, on_text_delta=None) -> LLMResponse:
            tnames = {t["function"]["name"] for t in tools}
            turn = len(seen_schemas_by_turn)
            seen_schemas_by_turn.append(tnames)

            if turn == 0:
                # Two empty search_text calls in one turn -> triggers `text -> ast` escalation!
                return LLMResponse(
                    text="Searching for missing symbols",
                    tool_calls=[
                        ToolCall(id="s1", name="search_text", arguments={"query": "nonexistent_alpha"}),
                        ToolCall(id="s2", name="search_text", arguments={"query": "nonexistent_beta"}),
                    ],
                    usage=TokenUsage(prompt_tokens=200, completion_tokens=30, total_tokens=230),
                )
            if turn == 1:
                # AST tools must now be unlocked; read & apply an incomplete edit, then fail run_tests (#1)
                assert {"search_ast", "read_symbol", "find_references"}.issubset(tnames)
                assert "explore_codebase" not in tnames
                return LLMResponse(
                    text="Reading symbol via newly unlocked read_symbol",
                    tool_calls=[
                        ToolCall(id="rs1", name="read_symbol", arguments={"path": "service.py", "symbol": "compute"}),
                    ],
                    usage=TokenUsage(prompt_tokens=260, completion_tokens=25, total_tokens=285),
                )
            if turn == 2:
                return LLMResponse(
                    text="Trying wrong edit #1 and running tests",
                    tool_calls=[
                        ToolCall(
                            id="e1",
                            name="replace_in_file",
                            arguments={"path": "service.py", "old_text": "return x - 1", "new_text": "return x + 2"},
                        ),
                        ToolCall(id="t1", name="run_tests", arguments={}),
                    ],
                    usage=TokenUsage(prompt_tokens=300, completion_tokens=40, total_tokens=340),
                )
            if turn == 3:
                # Second failing test run after edit -> triggers `ast -> explore` escalation!
                return LLMResponse(
                    text="Re-running tests (#2 fail)",
                    tool_calls=[ToolCall(id="t2", name="run_tests", arguments={"target": "tests/test_service.py"})],
                    usage=TokenUsage(prompt_tokens=340, completion_tokens=20, total_tokens=360),
                )
            if turn == 4:
                assert "explore_codebase" in tnames
                return LLMResponse(
                    text="Applying final fix and verifying",
                    tool_calls=[
                        ToolCall(
                            id="e2",
                            name="replace_in_file",
                            arguments={"path": "service.py", "old_text": "return x + 2", "new_text": "return x + 1"},
                        ),
                        ToolCall(id="t3", name="run_tests", arguments={}),
                    ],
                    usage=TokenUsage(prompt_tokens=390, completion_tokens=40, total_tokens=430),
                )
            return LLMResponse(
                text="Fixed compute(x) off-by-one bug and verified tests.",
                tool_calls=[],
                usage=TokenUsage(prompt_tokens=420, completion_tokens=20, total_tokens=440),
            )

    task = TaskSpec(
        task_id="esc_probe",
        title="Fix compute",
        description="compute(3) should return 4.",
        repo_dir=str(repo),
        visible_tests=["tests/test_service.py"],
        hidden_tests_dir=str(repo / "tests"),
    )

    events: list[dict[str, Any]] = []
    checkpoints = []
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(repo, "v34-esc")
        rt = AgentRuntime(
            EscalationProbeLLM(),
            max_steps=8,
            max_tokens=40000,
            enable_dynamic_escalation=True,
            artifacts_dir=tmp_path / "art",
            transcripts_dir=tmp_path / "tr",
        )
        trace = rt.run(
            task,
            sb,
            mode="dynamic",
            event_callback=events.append,
            checkpoint_callback=checkpoints.append,
        )
    finally:
        sb.cleanup()

    assert trace.status == RunStatus.COMPLETED, trace.error
    assert all(res.ok and res.output.startswith("No matches found") for res in trace.steps[0].tool_results)
    assert "search_ast" not in seen_schemas_by_turn[0]
    assert "find_references" in seen_schemas_by_turn[1]
    assert "explore_codebase" in seen_schemas_by_turn[4]
    assert len(trace.escalation_events) == 2
    assert trace.escalation_events[0]["from_tier"] == "text"
    assert trace.escalation_events[0]["to_tier"] == "ast"
    assert trace.escalation_events[0]["trigger"] == "search_miss_streak"
    assert trace.escalation_events[1]["from_tier"] == "ast"
    assert trace.escalation_events[1]["to_tier"] == "explore"
    assert trace.escalation_events[1]["trigger"] == "repeated_test_failure"
    assert "escalated@step=1:text->ast" in trace.selected_mode_reason
    assert "escalated@step=4:ast->explore" in trace.selected_mode_reason
    assert [e["to_tier"] for e in events if e.get("type") == "escalation"] == ["ast", "explore"]
    store = SqliteTraceRepository(tmp_path / "db", tmp_path / "runs")
    store.save_trace(trace)
    assert store.load_full_run(trace.run_id)[0].escalation_events == trace.escalation_events
    assert EscalationTracker.restore(checkpoints[0]["escalation_state"]).current_tier == "ast"
    assert EscalationTracker.restore(checkpoints[-1]["escalation_state"]).current_tier == "explore"


def test_friction_boundaries_and_consecutive_failures():
    def observe(state, name, text, budget=3501, path="pkg/core.py"):
        return state.observe_step(
            [ToolCall(id="tool", name=name, arguments={"path": path})],
            [ToolResult(tool_call_id="tool", name=name, ok=True, output=text)],
            step_index=2, max_steps=10, remaining_tokens=budget, max_tokens=10000,
        )
    tracker = EscalationTracker()
    assert not observe(tracker, "read_file", "File: pkg/core.py (lines 1-2 of 449)").unlock_ast
    assert observe(tracker, "read_file", "File: pkg/core.py (lines 1-2 of 450)").unlock_ast
    observe(tracker, "replace_in_file", "OK")
    observe(tracker, "run_tests", "[EXIT=1 | 20ms]")
    observe(tracker, "run_tests", "[EXIT=0 | 22ms]")
    assert not observe(tracker, "run_tests", "[EXIT=1 | 20ms]").unlock_explore
    saved = tracker.snapshot()
    assert not observe(tracker, "run_tests", "[EXIT=1 | 20ms]", budget=3500).unlock_explore
    restored = EscalationTracker.restore(saved)
    assert observe(restored, "run_tests", "[EXIT=1 | 20ms]").unlock_explore
    assert not observe(restored, "run_tests", "[EXIT=1 | 20ms]").unlock_explore

    tracker = EscalationTracker()
    for path in ("one.py", "two.py", "test_one.py"):
        observe(tracker, "read_file", "ok", path=path)
    observe(tracker, "search_text", "No matches found", path=".")
    event = observe(tracker, "search_text", "... [match limit 50 reached; narrow query or path]", path=".")
    assert event.unlock_ast and not event.unlock_explore
    assert observe(tracker, "read_file", "ok", path="three.py").unlock_explore
