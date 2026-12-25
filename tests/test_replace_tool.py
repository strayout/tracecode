from __future__ import annotations

from pathlib import Path

import pytest

from tracecode.models import ToolCall
from tracecode.sandbox.base import validate_rel_path
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.tools import build_tool_registry


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "calc.py").write_text(
        """class Calculator:
    def add(self, a: int, b: int) -> int:
        return a - b

    def dup(self) -> int:
        return 1

    def dup_two(self) -> int:
        return 1


def helper(x: int) -> int:
    return x * 2
""",
        encoding="utf-8",
    )
    (repo / "tests" / "test_calc.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    return repo


def test_path_validation_blocks_traversal_and_git():
    for bad in ["../secret", "a/../../etc/passwd", "/etc/passwd", "C:\\Windows\\win.ini", ".git/config", "foo\x00bar"]:
        with pytest.raises(ValueError):
            validate_rel_path(bad)
    assert validate_rel_path("pkg\\calc.py") == "pkg/calc.py"


def test_replace_in_file_exact_ambiguous_missing_and_guard(sample_repo: Path):
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(sample_repo, "unit-replace-1")
        reg = build_tool_registry(sb, enable_ast=True, allow_test_edits=False)

        # Missing match returns close-line hint
        miss = reg.execute(
            ToolCall(
                id="1",
                name="replace_in_file",
                arguments={"path": "pkg/calc.py", "old_text": "return a + b + c", "new_text": "return a + b"},
            )
        )
        assert not miss.ok
        assert "Near line" in (miss.error or "")

        # Ambiguous match refuses edit and reports line numbers
        amb = reg.execute(
            ToolCall(
                id="2",
                name="replace_in_file",
                arguments={"path": "pkg/calc.py", "old_text": "        return 1", "new_text": "        return 2"},
            )
        )
        assert not amb.ok
        assert "matched 2 times" in (amb.error or "")

        # Test-file guard denies editing tests/
        denied = reg.execute(
            ToolCall(
                id="3",
                name="replace_in_file",
                arguments={"path": "tests/test_calc.py", "old_text": "assert True", "new_text": "assert 1 == 1"},
            )
        )
        assert not denied.ok
        assert "Policy denied" in (denied.error or "")

        # Exact unique edit succeeds
        ok = reg.execute(
            ToolCall(
                id="4",
                name="replace_in_file",
                arguments={
                    "path": "pkg/calc.py",
                    "old_text": "    def add(self, a: int, b: int) -> int:\n        return a - b",
                    "new_text": "    def add(self, a: int, b: int) -> int:\n        return a + b",
                },
            )
        )
        assert ok.ok
        assert "return a + b" in sb.read_file("pkg/calc.py")

        # AST tool locates class, method, and top-level function with line spans
        ast_res = reg.execute(ToolCall(id="5", name="search_ast", arguments={"symbol": "add"}))
        assert ast_res.ok
        assert "pkg/calc.py:2-3:" in ast_res.output
        assert "Calculator.def add" in ast_res.output

        ast_all = reg.execute(ToolCall(id="6", name="search_ast", arguments={}))
        assert ast_all.ok
        assert "def helper(x: int) -> int" in ast_all.output
    finally:
        sb.cleanup()


def test_run_tests_rejects_shell_injection(sample_repo: Path):
    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(sample_repo, "unit-inject-1")
        reg = build_tool_registry(sb, enable_ast=False)
        res = reg.execute(
            ToolCall(id="1", name="run_tests", arguments={"target": "tests/test_calc.py; echo PWNED"})
        )
        assert not res.ok
        assert "metacharacters" in (res.error or "").lower()
    finally:
        sb.cleanup()
