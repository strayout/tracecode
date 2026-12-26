from __future__ import annotations

import sys
from pathlib import Path

from tracecode.mcp.client import McpManager
from tracecode.models import ToolCall
from tracecode.runtime.permissions import PermissionEngine
from tracecode.tools import ToolRegistry

SERVER_SCRIPT = str(Path(__file__).resolve().parent.parent / "tracecode" / "mcp" / "repo_intel_server.py")
SAMPLE_REPO = str(Path(__file__).resolve().parent.parent / "benchmarks" / "tasks" / "task_01_interval_scheduler" / "repo")


def test_mcp_stdio_repo_intel_and_policy_and_degradation(monkeypatch):
    monkeypatch.setenv("TRACECODE_MCP_ALLOWED_ROOTS", SAMPLE_REPO)
    mgr = McpManager(
        host_policy={
            ("repo_intel", "project_outline"): "allow",
            ("repo_intel", "search_symbols"): "ask",
        },
        request_timeout_sec=10.0,
    )
    try:
        ok = mgr.connect_server("repo_intel", sys.executable, [SERVER_SCRIPT])
        assert ok is True

        # Bad server degrades gracefully without crashing
        bad = mgr.connect_server("broken", "definitely_nonexistent_binary_xyz_123", [])
        assert bad is False

        status = mgr.get_status()
        assert status["connected_count"] == 1
        assert status["degraded_count"] == 1

        defs = mgr.get_tool_defs(builtin_names={"read_file"})
        names = [d.name for d in defs]
        assert "mcp__repo_intel__project_outline" in names
        assert "mcp__repo_intel__search_symbols" in names

        # Invoke real stdio tool via ToolRegistry
        reg = ToolRegistry()
        for d in defs:
            reg.register(d)
        out = reg.execute(
            ToolCall(id="m1", name="mcp__repo_intel__project_outline", arguments={"repo_dir": SAMPLE_REPO})
        )
        assert out.ok, out.error
        assert "Python files:" in out.output
        assert "intervals.py" in out.output

        sym = reg.execute(
            ToolCall(id="m2", name="mcp__repo_intel__search_symbols", arguments={"repo_dir": SAMPLE_REPO, "query": "overlap"})
        )
        assert sym.ok, sym.error
        assert "intervals_overlap" in sym.output

        # Host policy overrides server self-reported readOnlyHint!
        pe = PermissionEngine(
            mode="default",
            has_approval_callback=True,
            mcp_host_policy=mgr.host_policy,
        )
        assert pe.evaluate(ToolCall(id="p1", name="mcp__repo_intel__project_outline")).action == "allow"
        assert pe.evaluate(ToolCall(id="p2", name="mcp__repo_intel__search_symbols")).action == "ask"
        assert pe.evaluate(ToolCall(id="p3", name="mcp__repo_intel__unknown_tool")).action == "ask"
    finally:
        mgr.close_all()


def test_mcp_python_placeholder_expands_without_env(monkeypatch):
    monkeypatch.delenv("PYTHON", raising=False)
    mgr = McpManager(request_timeout_sec=10.0)
    try:
        ok = mgr.connect_server("repo_intel", "${PYTHON}", [SERVER_SCRIPT])
        assert ok is True
        assert mgr.get_status()["connected_count"] == 1
        assert mgr.get_status()["degraded_count"] == 0
    finally:
        mgr.close_all()


def test_mcp_repo_intel_fails_closed_without_allowed_roots(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("TRACECODE_MCP_ALLOWED_ROOTS", raising=False)
    mgr = McpManager(request_timeout_sec=10.0)
    try:
        assert mgr.connect_server("repo_intel", sys.executable, [SERVER_SCRIPT]) is True
        defs = mgr.get_tool_defs()
        reg = ToolRegistry()
        for d in defs:
            reg.register(d)
        denied = reg.execute(
            ToolCall(id="d1", name="mcp__repo_intel__project_outline", arguments={"repo_dir": SAMPLE_REPO})
        )
        assert not denied.ok
        assert "TRACECODE_MCP_ALLOWED_ROOTS" in (denied.error or denied.output)
    finally:
        mgr.close_all()

    outside = tmp_path / "outside_repo"
    outside.mkdir()
    monkeypatch.setenv("TRACECODE_MCP_ALLOWED_ROOTS", SAMPLE_REPO)
    mgr2 = McpManager(request_timeout_sec=10.0)
    try:
        assert mgr2.connect_server("repo_intel", sys.executable, [SERVER_SCRIPT]) is True
        defs2 = mgr2.get_tool_defs()
        reg2 = ToolRegistry()
        for d in defs2:
            reg2.register(d)
        denied2 = reg2.execute(
            ToolCall(id="d2", name="mcp__repo_intel__project_outline", arguments={"repo_dir": str(outside)})
        )
        assert not denied2.ok
        assert "outside TRACECODE_MCP_ALLOWED_ROOTS" in (denied2.error or denied2.output)
    finally:
        mgr2.close_all()


def test_mcp_host_allow_does_not_imply_read_only():
    mgr = McpManager(
        host_policy={("repo_intel", "project_outline"): "allow", ("repo_intel", "search_symbols"): "allow"},
        read_only_tools={("repo_intel", "project_outline")},
    )
    mgr._tools = [
        {"serverName": "repo_intel", "name": "project_outline", "description": "outline", "inputSchema": {"type": "object", "properties": {}}},
        {"serverName": "repo_intel", "name": "search_symbols", "description": "symbols", "inputSchema": {"type": "object", "properties": {}}},
    ]
    defs = {d.name: d for d in mgr.get_tool_defs()}
    assert defs["mcp__repo_intel__project_outline"].sensitive is False
    assert defs["mcp__repo_intel__project_outline"].read_only is True
    assert defs["mcp__repo_intel__search_symbols"].sensitive is False
    assert defs["mcp__repo_intel__search_symbols"].read_only is False
