from __future__ import annotations

import json
from pathlib import Path

import pytest

from tracecode import cli
from tracecode.config import Settings
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime


def _temp_settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "tc.db",
        runs_dir=tmp_path / "runs",
        artifacts_dir=tmp_path / "artifacts",
        transcripts_dir=tmp_path / "transcripts",
        sandbox_backend="local_temp",
        storage_backend="sqlite",
        event_bus="memory",
        max_steps=8,
        max_tokens=40000,
    )


def test_cli_mock_json_outputs_passing_summary(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: _temp_settings(tmp_path))
    rc = cli.main(["--mock", "--backend", "local_temp", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["effective_mode"] == "text"
    assert payload["status"] == "completed"
    assert payload["visible_pass"] is True
    assert payload["hidden_pass"] is True
    assert payload["regression_pass"] is True
    assert payload["cheating_detected"] is False


def test_cli_auto_routes_and_upgrades_oneshot_for_local_project(tmp_path: Path, monkeypatch, capsys):
    proj = tmp_path / "tiny_proj"
    proj.mkdir()
    (proj / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8", newline="\n")

    monkeypatch.setattr(cli, "load_settings", lambda: _temp_settings(tmp_path))
    monkeypatch.setattr(
        cli.ComplexityRouter,
        "select_mode",
        staticmethod(lambda _repo, _prompt: ("oneshot", "compact repo")),
    )

    captured: dict[str, object] = {}
    orig_run = AgentRuntime.run

    def spy_run(self, task, sandbox, **kwargs):
        captured["mode"] = kwargs.get("mode")
        captured["selected_mode_reason"] = kwargs.get("selected_mode_reason")
        captured["workspace_type"] = kwargs.get("workspace_type")
        return orig_run(self, task, sandbox, **kwargs)

    monkeypatch.setattr(AgentRuntime, "run", spy_run)
    mock_llm = MockLLMClient(
        responses=[
            LLMResponse(tool_calls=[ToolCall(id="r1", name="read_file", arguments={"path": "app.py"})]),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="e1",
                        name="replace_in_file",
                        arguments={"path": "app.py", "old_text": "return a - b", "new_text": "return a + b"},
                    )
                ]
            ),
            LLMResponse(text="Fixed add().", tool_calls=[]),
        ],
        model_name="mock-cli",
    )
    monkeypatch.setattr(cli, "_build_mock_interval_client", lambda: mock_llm)

    rc = cli.main(
        [
            "--project",
            str(proj),
            "--prompt",
            "Fix add()",
            "--mode",
            "auto",
            "--backend",
            "local_temp",
            "--mock",
            "--apply",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert captured["mode"] == "text"
    assert "upgraded to text" in str(captured["selected_mode_reason"])
    assert captured["workspace_type"] == "local_project"
    assert payload["requested_mode"] == "auto"
    assert payload["effective_mode"] == "text"
    assert payload["applied"] is True
    assert "return a + b" in (proj / "app.py").read_text(encoding="utf-8")


def test_cli_explore_mode_wires_explore_subagent_tool(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: _temp_settings(tmp_path))

    seen: dict[str, object] = {}
    orig_init = AgentRuntime.__init__

    def spy_init(self, llm, **kwargs):
        seen.update(kwargs)
        orig_init(self, llm, **kwargs)

    monkeypatch.setattr(AgentRuntime, "__init__", spy_init)
    mock_llm = MockLLMClient(
        responses=[
            LLMResponse(
                text="Checked codebase.",
                tool_calls=[],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110),
            )
        ],
        model_name="mock-explore",
    )
    monkeypatch.setattr(cli, "_build_mock_interval_client", lambda: mock_llm)

    proj = tmp_path / "exp_proj"
    proj.mkdir()
    (proj / "mod.py").write_text("x = 1\n", encoding="utf-8")

    rc = cli.main(
        [
            "--project",
            str(proj),
            "--prompt",
            "Summarize mod.py",
            "--mode",
            "explore",
            "--permission-mode",
            "plan_readonly",
            "--goal-judge",
            "--verify-before-stop",
            "--max-steps",
            "5",
            "--max-tokens",
            "12000",
            "--backend",
            "local_temp",
            "--mock",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert seen["enable_explore_subagent"] is True
    assert seen["goal_judge"] is True
    assert seen["verify_before_stop"] is True
    assert seen["max_steps"] == 5
    assert seen["max_tokens"] == 12000
    assert payload["effective_mode"] == "explore"
    assert payload["status"] == "completed"


def test_cli_auto_benchmark_oneshot_calls_run_oneshot(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "load_settings", lambda: _temp_settings(tmp_path))
    monkeypatch.setattr(
        cli.ComplexityRouter,
        "select_mode",
        staticmethod(lambda _repo, _prompt: ("oneshot", "compact benchmark")),
    )
    called = {"oneshot": False}
    orig_oneshot = cli.run_oneshot

    def spy_oneshot(task, sandbox, llm, **kwargs):
        called["oneshot"] = True
        return orig_oneshot(task, sandbox, llm, **kwargs)

    monkeypatch.setattr(cli, "run_oneshot", spy_oneshot)
    mock_llm = MockLLMClient(
        responses=[
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="o1",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "    return a_start <= b_end and b_start <= a_end",
                            "new_text": "    return a_start < b_end and b_start < a_end",
                        },
                    )
                ]
            )
        ],
        model_name="mock-oneshot",
    )
    monkeypatch.setattr(cli, "_build_mock_interval_client", lambda: mock_llm)

    rc = cli.main(["--mode", "auto", "--backend", "local_temp", "--mock", "--json"])
    assert called["oneshot"] is True
    assert rc in (0, 1)
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload["requested_mode"] == "auto"
    assert payload["effective_mode"] == "oneshot"
