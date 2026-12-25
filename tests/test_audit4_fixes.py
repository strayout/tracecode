from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tracecode.config import Settings
from tracecode.eval.harness import load_task
from tracecode.eval.miniswe_baseline import run_miniswe_baseline
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import ApprovalDecision, RunStatus, RunTrace, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.permissions import PermissionEngine
from tracecode.runtime.workspace import WorkspaceService
from tracecode.sandbox.base import should_exclude_path
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.server.app import create_app
from tracecode.storage.sqlite_repo import SqliteTraceRepository

ROOT = Path(__file__).resolve().parent.parent
TASK1_DIR = ROOT / "benchmarks" / "tasks" / "task_01_interval_scheduler"


def test_h2_mcp_permission_hardening_and_canonicalization():
    # ask without approval callback MUST deny (never silently allow)
    pe_headless = PermissionEngine(
        mode="default",
        has_approval_callback=False,
        mcp_host_policy={("my.srv", "danger.op"): "ask"},
    )
    d = pe_headless.evaluate(ToolCall(id="1", name="mcp__my_srv__danger_op"))
    assert d.action == "deny" and d.source == "mcp_no_approval_channel"

    # plan_readonly MUST deny explicit allow if tool is not read-only
    pe_ro = PermissionEngine(
        mode="plan_readonly",
        has_approval_callback=True,
        mcp_host_policy={("srv", "mutate"): "allow"},
        tool_read_only_map={"mcp__srv__mutate": False},
    )
    d2 = pe_ro.evaluate(ToolCall(id="2", name="mcp__srv__mutate"))
    assert d2.action == "deny" and d2.source == "plan_readonly"

    # plan_readonly allows explicit allow when tool IS read-only
    pe_ro2 = PermissionEngine(
        mode="plan_readonly",
        has_approval_callback=False,
        mcp_host_policy={("repo_intel", "project_outline"): "allow"},
        tool_read_only_map={"mcp__repo_intel__project_outline": True},
    )
    assert pe_ro2.evaluate(ToolCall(id="3", name="mcp__repo_intel__project_outline")).action == "allow"


def test_h3_h4_workspace_apply_conflict_and_double_rollback(tmp_path: Path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("x = 1\n", encoding="utf-8", newline="\n")

    patch = (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1 +1 @@\n"
        "-x = 1\n"
        "+x = 2\n"
    )
    repo = SqliteTraceRepository(tmp_path / "t.db", tmp_path / "runs")
    cfg = Settings(db_path=tmp_path / "t.db", runs_dir=tmp_path / "runs", sandbox_backend="local_temp")
    ws = WorkspaceService(repo, cfg)
    tr = RunTrace(
        run_id="ws-h4-test",
        task_id="local",
        mode="text",
        model="mock",
        sandbox_backend="local_temp_fallback",
        status=RunStatus.COMPLETED,
        patch_diff=patch,
        modified_files=["app.py"],
        workspace_type="local_project",
        source_repo_dir=str(proj),
    )
    repo.save_trace(tr)

    # First apply succeeds and records pre/post sha256
    res = ws.apply_patch_to_project("ws-h4-test")
    assert res["status"] == "applied"
    assert (proj / "app.py").read_text(encoding="utf-8") == "x = 2\n"

    # Re-apply while still applied must fail
    with pytest.raises(RuntimeError, match="already applied"):
        ws.apply_patch_to_project("ws-h4-test")

    # Simulate user modifying file post-apply -> rollback MUST refuse to clobber
    (proj / "app.py").write_text("x = 999\n", encoding="utf-8", newline="\n")
    with pytest.raises(RuntimeError, match="Rollback conflict"):
        ws.rollback_patch("ws-h4-test")
    assert (proj / "app.py").read_text(encoding="utf-8") == "x = 999\n"

    # Restore exact post-apply content -> rollback succeeds byte-exact
    (proj / "app.py").write_text("x = 2\n", encoding="utf-8", newline="\n")
    rb = ws.rollback_patch("ws-h4-test")
    assert rb["status"] == "rolled_back"
    assert (proj / "app.py").read_text(encoding="utf-8") == "x = 1\n"

    # Double-rollback must fail
    with pytest.raises(RuntimeError, match="not currently applied"):
        ws.rollback_patch("ws-h4-test")


def test_h5_secret_exclusions_and_case_insensitive_dirs():
    assert should_exclude_path(".env") is True
    assert should_exclude_path(".env_prod") is True
    assert should_exclude_path(".env.local") is True
    assert should_exclude_path(".env.example") is False
    assert should_exclude_path(".VENV/lib/x.py") is True
    assert should_exclude_path("sub/server.key") is True


def test_h6_apply_target_root_binding_returns_403(tmp_path: Path):
    proj_a = tmp_path / "proj_a"
    proj_b = tmp_path / "proj_b"
    proj_a.mkdir()
    proj_b.mkdir()
    (proj_a / "a.py").write_text("a=1\n", encoding="utf-8")
    (proj_b / "a.py").write_text("a=1\n", encoding="utf-8")

    cfg = Settings(db_path=tmp_path / "t.db", runs_dir=tmp_path / "runs", sandbox_backend="local_temp")
    repo = SqliteTraceRepository(cfg.db_path, cfg.runs_dir)
    app = create_app(settings=cfg, results_dir=tmp_path / "no_res", demo_dir=tmp_path / "no_demo", real_demo_dir=tmp_path / "no_rd")
    tr = RunTrace(
        run_id="bind-test",
        task_id="local",
        mode="text",
        model="mock",
        sandbox_backend="local_temp_fallback",
        status=RunStatus.COMPLETED,
        patch_diff="",
        workspace_type="local_project",
        source_repo_dir=str(proj_a),
    )
    repo.save_trace(tr)

    with TestClient(app) as client:
        r = client.post("/api/runs/bind-test/apply", json={"target_root": str(proj_b)})
        assert r.status_code == 403


def test_h7_miniswe_refuses_unsafe_local_by_default():
    task = load_task(TASK1_DIR)
    sb = LocalTempSandbox()
    llm = MockLLMClient(responses=[LLMResponse(text="done", tool_calls=[])])
    with pytest.raises(RuntimeError, match="isolated Docker sandbox"):
        run_miniswe_baseline(task, sb, llm, run_id="ms-unsafe")


def test_m4_m5_permission_decisions_persisted_and_cancel_skips_writes(tmp_path: Path):
    task = load_task(TASK1_DIR)
    llm = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[
                    ToolCall(id="r1", name="read_file", arguments={"path": "scheduler/intervals.py"}),
                    ToolCall(
                        id="w1",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "return a_start <= b_end and b_start <= a_end",
                            "new_text": "return a_start < b_end and b_start < a_end",
                        },
                    ),
                ]
            ),
            LLMResponse(text="done", tool_calls=[]),
        ]
    )
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(task.repo_dir, "m4-m5")
        def reject_abort(_req):
            return ApprovalDecision(approved=False, note="abort", abort_run=True)
        tr = AgentRuntime(llm, max_steps=4, artifacts_dir=tmp_path / "a", transcripts_dir=tmp_path / "t").run(
            task, sb, approval_callback=reject_abort
        )
    finally:
        sb.cleanup()

    # M5: permission_decisions MUST be populated on step!
    assert len(tr.steps[0].permission_decisions) == 2
    assert tr.steps[0].permission_decisions[0]["action"] == "allow"
    assert tr.steps[0].permission_decisions[1]["action"] == "deny"
    # M4: read_file BEFORE aborted write must NOT execute either!
    assert tr.status == RunStatus.ABORTED
    assert tr.stop_reason == "approval_aborted"
    assert all(r.name != "read_file" or not r.ok for r in tr.steps[0].tool_results)
