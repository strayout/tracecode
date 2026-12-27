from __future__ import annotations

from pathlib import Path

import pytest

from tracecode.models import ToolCall
from tracecode.runtime.hooks import make_stop_verification_hook
from tracecode.runtime.permissions import PermissionEngine
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.tools import ReadFileState, ToolRegistry, build_tool_registry


def test_no_host_snippets_even_when_requested():
    reg = build_tool_registry(LocalTempSandbox(), include_run_python=True)
    assert reg.get("run_python") is None
    call = ToolCall(id="rp0", name="run_python", arguments={"code": "print('unexpected')"})
    assert not reg.execute(call).ok


def test_run_python_encoding_and_permission_matrix(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    # Emulate the command transport for trusted encoding fixtures only.
    # Real Docker isolation is exercised separately in the integration suite.
    class EncodingFixture(LocalTempSandbox):
        isolation_mode = "docker_local"

    sb = EncodingFixture()
    try:
        sb.prepare_workspace(repo, "v32-runpy")
        reg = build_tool_registry(sb, enable_ast=True, enforce_read_before_edit=True)
        # Quotes, newlines, dollar signs & backticks must survive base64 encoding cleanly
        snippet = (
            "from calc import add\n"
            "assert add(2, 3) == 5\n"
            "print(\"hello 'world' $HOME `id`\")\n"
        )
        res = reg.execute(ToolCall(id="rp1", name="run_python", arguments={"code": snippet}))
        assert res.ok, res.error
        assert res.output.startswith("[EXIT=0 |")
        assert "hello 'world' $HOME `id`" in res.output

        # Failing script returns EXIT=1 with traceback in output
        bad = reg.execute(ToolCall(id="rp2", name="run_python", arguments={"code": "raise ValueError('boom')"}))
        assert bad.ok
        assert bad.output.startswith("[EXIT=1 |")
        assert "ValueError: boom" in bad.output
    finally:
        sb.cleanup()

    # Permission matrix: plan_readonly -> deny, interactive default -> ask, headless/accept_edits -> allow
    call = ToolCall(id="rp3", name="run_python", arguments={"code": "print(1)"})
    assert PermissionEngine(mode="plan_readonly", has_approval_callback=True).evaluate(call).action == "deny"
    assert PermissionEngine(mode="default", has_approval_callback=True).evaluate(call).action == "ask"
    assert PermissionEngine(mode="default", has_approval_callback=False).evaluate(call).action == "allow"
    assert PermissionEngine(mode="accept_edits", has_approval_callback=True).evaluate(call).action == "allow"


def test_upgraded_search_ast_skips_tests_caps_40_and_read_symbol_unlocks_edit(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    # 55 functions in source + 20 in tests (tests must be skipped by default)
    src_lines = [
        f"def func_{i:02d}(alpha: 'VeryLongAnnotationTypeNameHere' = {i}) -> 'AnotherLongReturnTypeAnnotationNameHere':\n"
        f"    return alpha + {i}\n"
        for i in range(55)
    ]
    src_lines.append(
        "\nclass Widget:\n"
        "    def compute(self, x: int) -> int:\n"
        "        return x * 2\n"
    )
    (repo / "mod.py").write_text("\n".join(src_lines), encoding="utf-8")
    (repo / "tests" / "test_mod.py").write_text(
        "\n".join(f"def test_case_{i}():\n    assert True\n" for i in range(20)),
        encoding="utf-8",
    )

    sb = LocalTempSandbox()
    try:
        sb.prepare_workspace(repo, "v32-ast")
        rfs = ReadFileState()
        reg = build_tool_registry(sb, enable_ast=True, read_file_state=rfs, enforce_read_before_edit=True)

        out = reg.execute(ToolCall(id="a1", name="search_ast", arguments={"path": "."}))
        assert out.ok, out.error
        assert "test_case_" not in out.output
        assert "symbol limit 40 reached" in out.output
        assert "..." in out.output  # verbose signature truncated

        # include_tests=True finds tests
        out_t = reg.execute(
            ToolCall(id="a2", name="search_ast", arguments={"path": ".", "symbol": "test_case_0", "include_tests": True})
        )
        assert out_t.ok and "test_case_0" in out_t.output

        # read_symbol extracts Widget.compute AND records read_file_state so replace_in_file works directly
        sym = reg.execute(ToolCall(id="a3", name="read_symbol", arguments={"path": "mod.py", "symbol": "Widget.compute"}))
        assert sym.ok, sym.error
        assert "def compute(self, x: int) -> int:" in sym.output
        assert "return x * 2" in sym.output

        ed = reg.execute(
            ToolCall(
                id="e1",
                name="replace_in_file",
                arguments={"path": "mod.py", "old_text": "return x * 2", "new_text": "return x * 3"},
            )
        )
        assert ed.ok, ed.error
        assert "return x * 3" in sb.read_file("mod.py")
    finally:
        sb.cleanup()


def test_stop_hook_bugfix_no_patch_guard():
    hook_bug = make_stop_verification_hook(max_nudges=1, require_patch_on_bugfix=True, max_no_patch_nudges=1)
    # First stop without edits on bugfix nudges once
    msg1 = hook_bug(1, [], False, "I finished analyzing.", None)
    assert msg1 is not None and msg1.force_continue_prompt is not None
    assert "have not edited any source file" in msg1.force_continue_prompt
    # Second stop allows exit cleanly (never infinite loop)
    msg2 = hook_bug(2, [], False, "Cannot fix in repo.", None)
    assert msg2 is None

    # Non-bugfix tasks do NOT nudge on empty modified_files
    hook_qa = make_stop_verification_hook(max_nudges=1, require_patch_on_bugfix=False)
    assert hook_qa(1, [], False, "Here is my analysis.", None) is None


def test_runtime_enable_run_python_gating_and_prompt(tmp_path: Path):
    from tracecode.llm.base import BaseLLMClient, LLMResponse
    from tracecode.models import TaskSpec, TokenUsage
    from tracecode.runtime.loop import AgentRuntime

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    class CaptureLLM(BaseLLMClient):
        model_name = "capture"

        def __init__(self) -> None:
            self.schemas: list[str] = []
            self.system_prompt = ""

        def generate(self, messages, tools, *, on_text_delta=None):
            if not self.schemas:
                self.system_prompt = messages[0]["content"]
                self.schemas = [t["function"]["name"] for t in tools]
            return LLMResponse(text="done", tool_calls=[], usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15))

    class DockerShim(LocalTempSandbox):
        isolation_mode = "docker_local"

    task = TaskSpec(
        task_id="t1",
        title="t",
        description="d",
        repo_dir=str(repo),
        visible_tests=[],
        hidden_tests_dir=str(repo),
        target_files=["m.py"],
        category="bugfix",
    )

    # Disabled: run_python absent from both tool schemas and system prompt; read_symbol & search_ast remain.
    sb_off = DockerShim()
    llm_off = CaptureLLM()
    try:
        sb_off.prepare_workspace(repo, "rp-off")
        AgentRuntime(
            llm_off,
            enable_run_python=False,
            verify_before_stop=True,
            artifacts_dir=tmp_path / "a1",
            transcripts_dir=tmp_path / "t1",
        ).run(task, sb_off, mode="ast", run_id="rp-off")
    finally:
        sb_off.cleanup()
    assert "run_python" not in llm_off.schemas
    assert "run_python" not in llm_off.system_prompt
    assert "read_symbol" in llm_off.schemas
    assert "search_ast" in llm_off.schemas

    # Default enabled on Docker sandbox: run_python registered with strictly on-demand Rule 6 guidance.
    sb_on = DockerShim()
    llm_on = CaptureLLM()
    try:
        sb_on.prepare_workspace(repo, "rp-on")
        AgentRuntime(
            llm_on,
            verify_before_stop=True,
            artifacts_dir=tmp_path / "a2",
            transcripts_dir=tmp_path / "t2",
        ).run(task, sb_on, mode="ast", run_id="rp-on")
    finally:
        sb_on.cleanup()
    assert "run_python" in llm_on.schemas
    assert "ONLY if `run_tests` already passes" in llm_on.system_prompt
