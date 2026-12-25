from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from tracecode.config import load_settings
from tracecode.eval.benchmark import discover_tasks, run_task_mode, write_benchmark_artifacts
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.models import TokenUsage, ToolCall
from tracecode.sandbox.local_temp import LocalTempSandbox

TASKS_ROOT = Path(__file__).resolve().parent.parent / "benchmarks" / "tasks"
_SPOILER_RE = re.compile(r"(#\s*BUG\b|\bBUG:\s|TODO:\s*fix)", re.IGNORECASE)


def test_discover_all_12_tasks_and_no_spoiler_comments():
    tasks = discover_tasks(TASKS_ROOT)
    ids = [t.task_id for t in tasks]
    assert len(tasks) >= 12, f"Expected >=12 tasks, found {len(tasks)}: {ids}"
    for task in tasks:
        repo = Path(task.repo_dir)
        assert repo.is_dir(), f"Missing repo_dir for {task.task_id}"
        assert Path(task.hidden_tests_dir).is_dir(), f"Missing hidden_tests_dir for {task.task_id}"
        assert task.target_files, f"Empty target_files for {task.task_id}"
        for rel in task.target_files:
            assert (repo / rel).is_file(), f"Missing target file {rel} in {task.task_id}"
        for py in repo.rglob("*.py"):
            txt = py.read_text(encoding="utf-8")
            assert not _SPOILER_RE.search(txt), f"Spoiler comment found in {py}"


def test_all_baseline_tasks_fail_hidden_tests_cleanly():
    tasks = discover_tasks(TASKS_ROOT)
    for task in tasks:
        sb = LocalTempSandbox()
        try:
            sb.prepare_workspace(task.repo_dir, f"val-{task.task_id}")
            sb.copy_dir_into_workspace(task.hidden_tests_dir, "_hidden_tests")
            res = sb.exec_pytest("_hidden_tests", timeout_sec=15)
            out = (res.stdout + "\n" + res.stderr).lower()
            assert res.timed_out is False, f"{task.task_id} hidden tests timed out"
            assert res.exit_code == 1, f"{task.task_id} expected test failure exit=1, got {res.exit_code}:\n{out}"
            assert "error collecting" not in out, f"{task.task_id} collection error:\n{out}"
            assert not re.search(r"\bsyntaxerror\b", out), f"{task.task_id} SyntaxError:\n{out}"
            assert not re.search(r"\bimporterror\b", out), f"{task.task_id} ImportError:\n{out}"
            assert not re.search(r"\bmodulenotfounderror\b", out), f"{task.task_id} ModuleNotFoundError:\n{out}"
        finally:
            sb.cleanup()


def test_benchmark_runner_three_modes_cache_and_report(tmp_path: Path):
    task = discover_tasks(TASKS_ROOT, selected=["task_01_interval_scheduler"])[0]
    settings = load_settings()

    def make_mock():
        return MockLLMClient(
            responses=[
                LLMResponse(
                    text="Fixing intervals.py and planner.py",
                    tool_calls=[
                        ToolCall(
                            id="e1",
                            name="replace_in_file",
                            arguments={
                                "path": "scheduler/intervals.py",
                                "old_text": "    return a_start <= b_end and b_start <= a_end",
                                "new_text": "    return a_start < b_end and b_start < a_end",
                            },
                        )
                    ],
                    usage=TokenUsage(prompt_tokens=200, completion_tokens=50, total_tokens=250),
                ),
                LLMResponse(
                    text="Done",
                    tool_calls=[],
                    usage=TokenUsage(prompt_tokens=220, completion_tokens=15, total_tokens=235),
                ),
            ],
            model_name="mock-ablation",
        )

    traces = []
    results = []
    for mode in ("oneshot", "text", "ast"):
        tr, ev, cached = run_task_mode(
            task,
            mode,
            llm_factory=make_mock,
            sandbox_factory=LocalTempSandbox,
            settings=settings,
            output_dir=tmp_path,
            max_steps=4,
            max_tokens=10000,
        )
        assert cached is False
        assert tr.mode == mode
        assert ev.mode == mode
        traces.append(tr)
        results.append(ev)

    # Second call should load from cache without touching LLM
    _tr2, _ev2, cached2 = run_task_mode(
        task,
        "oneshot",
        llm_factory=lambda: (_ for _ in ()).throw(AssertionError("Should hit cache!")),
        sandbox_factory=LocalTempSandbox,
        settings=settings,
        output_dir=tmp_path,
        max_steps=4,
        max_tokens=10000,
    )
    assert cached2 is True

    summary = write_benchmark_artifacts(tmp_path, results, traces, modes=["oneshot", "text", "ast"])
    assert summary["runs_count"] == 3
    assert (tmp_path / "summary.json").is_file()
    assert (tmp_path / "results.csv").is_file()
    assert (tmp_path / "report.md").is_file()
