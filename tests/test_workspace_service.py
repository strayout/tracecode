from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from tracecode.config import Settings
from tracecode.eval.harness import load_task
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import RunStatus, TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.store import TraceStore
from tracecode.runtime.workspace import WorkspaceService, build_local_project_task
from tracecode.sandbox.base import is_safe_project_root, should_exclude_path
from tracecode.sandbox.local_temp import LocalTempSandbox

_DEFAULT_PROJ_ENV = os.getenv("TRACECODE_DEFAULT_PROJECT_PATH", "").strip()
HARMONY_SRC = Path(_DEFAULT_PROJ_ENV) if _DEFAULT_PROJ_ENV else None


def test_exclusion_rules_and_project_root_safety(tmp_path: Path):
    assert should_exclude_path(".env") is True
    assert should_exclude_path(".env.local") is True
    assert should_exclude_path("sub/server.key") is True
    assert should_exclude_path("node_modules/pkg/index.js") is True
    assert should_exclude_path(".venv/Lib/site.py") is True
    assert should_exclude_path(".tracecode_backups/r1/manifest.json") is True
    assert should_exclude_path("src/hybrid.py") is False

    assert is_safe_project_root(Path("C:\\")) is False
    assert is_safe_project_root(Path("C:\\Windows")) is False
    assert is_safe_project_root(tmp_path) is True


def test_workspace_apply_and_rollback_on_temp_copy(tmp_path: Path):
    # Copy a tiny synthetic non-git project (and add .env + >5MB file to verify exclusion).
    proj_dir = tmp_path / "demo_proj"
    (proj_dir / "src").mkdir(parents=True)
    (proj_dir / "tests").mkdir(parents=True)
    orig_code = "def greet(name: str) -> str:\n    return f'hi {name}'\n"
    (proj_dir / "src" / "greeter.py").write_text(orig_code, encoding="utf-8", newline="\n")
    (proj_dir / "tests" / "test_greeter.py").write_text(
        "from src.greeter import greet\ndef test_greet():\n    assert greet('world') == 'hello world'\n",
        encoding="utf-8",
        newline="\n",
    )
    (proj_dir / ".env").write_text("OPENAI_API_KEY=sk-top-secret-never-copy\n", encoding="utf-8")
    (proj_dir / "huge.bin").write_bytes(b"0" * (6 * 1024 * 1024))

    store = TraceStore(tmp_path / "tc.db", tmp_path / "runs")
    cfg = Settings(db_path=tmp_path / "tc.db", runs_dir=tmp_path / "runs", sandbox_backend="local_temp")
    ws = WorkspaceService(store, cfg)
    proj = ws.register_project(proj_dir, name="DemoGreeter", default_test_cmd="tests/test_greeter.py")
    task = build_local_project_task(proj, "Fix greet() to return 'hello <name>' and create src/notes.txt")

    llm = MockLLMClient(
        responses=[
            LLMResponse(tool_calls=[ToolCall(id="1", name="read_file", arguments={"path": "src/greeter.py"})]),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="2",
                        name="replace_in_file",
                        arguments={
                            "path": "src/greeter.py",
                            "old_text": "return f'hi {name}'",
                            "new_text": "return f'hello {name}'",
                        },
                    ),
                    ToolCall(
                        id="3",
                        name="write_file",
                        arguments={"path": "src/notes.txt", "content": "updated by tracecode\n"},
                    ),
                ]
            ),
            LLMResponse(tool_calls=[ToolCall(id="4", name="run_tests", arguments={})]),
            LLMResponse(text="Fixed greet() and added src/notes.txt.", tool_calls=[]),
        ]
    )

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(proj_dir, "ws-test-1")
        # Confirm .env and >5MB binary were excluded from sandbox copy!
        files = sb.list_files(".")
        assert ".env" not in files
        assert "huge.bin" not in files

        tr = AgentRuntime(llm, max_steps=6, artifacts_dir=tmp_path / "a", transcripts_dir=tmp_path / "t").run(
            task,
            sb,
            run_id="ws-test-1",
            workspace_type="local_project",
            source_repo_dir=str(proj_dir),
        )
    finally:
        sb.cleanup()

    assert tr.status == RunStatus.COMPLETED
    assert "EXIT=0" in tr.steps[2].tool_results[0].output
    store.save_trace(tr)

    # Preview must NOT mutate target dir
    prev = ws.preview_apply("ws-test-1")
    assert prev["applicable"] is True
    assert prev["modified_files"] == ["src/greeter.py"]
    assert prev["created_files"] == ["src/notes.txt"]
    assert (proj_dir / "src" / "greeter.py").read_text(encoding="utf-8") == orig_code
    assert not (proj_dir / "src" / "notes.txt").exists()

    # Apply mutates target dir and creates backup manifest
    applied = ws.apply_patch_to_project("ws-test-1")
    assert applied["status"] == "applied"
    assert "hello {name}" in (proj_dir / "src" / "greeter.py").read_text(encoding="utf-8")
    assert (proj_dir / "src" / "notes.txt").is_file()

    # Rollback restores exact original bytes & deletes created file
    rb = ws.rollback_patch("ws-test-1")
    assert rb["status"] == "rolled_back"
    assert (proj_dir / "src" / "greeter.py").read_text(encoding="utf-8") == orig_code
    assert not (proj_dir / "src" / "notes.txt").exists()


@pytest.mark.skipif(HARMONY_SRC is None or not HARMONY_SRC.is_dir(), reason="TRACECODE_DEFAULT_PROJECT_PATH not configured or missing")
def test_openharmony_rag_copy_excludes_large_data_and_registers(tmp_path: Path):
    # Ensure we never mutate the configured project — only register and inspect a temp copy.
    assert HARMONY_SRC is not None
    copy_dir = tmp_path / "harmony_copy"
    shutil.copytree(HARMONY_SRC, copy_dir, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(copy_dir, "oh-copy-check")
        files = sb.list_files(".")
        assert "src/hybrid.py" in files
        assert "tests/test_rag.py" in files
        # vectors.npy (4.8MB) & qa.db (6.2MB) -> qa.db > 5MB must be excluded!
        assert "data/qa.db" not in files
    finally:
        sb.cleanup()
