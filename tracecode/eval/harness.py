from __future__ import annotations

import json
import re
import shlex
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from tracecode.models import EvalResult, RunTrace, TaskSpec
from tracecode.sandbox.base import SandboxBackend, is_test_path
from tracecode.tools.registry import truncate_output

SandboxFactory = Callable[[], SandboxBackend]

_DIFF_HEADER_RE = re.compile(r'^diff --git (?:"?a/(.+?)"?) (?:"?b/(.+?)"?)$')


def _strip_dot_slash(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def split_diff_sections(patch_diff: str) -> list[tuple[list[str], str]]:
    """Split a unified git diff into (referenced_paths, section_text) tuples.

    Only inspects metadata lines before the first `@@` hunk so deleted content lines
    starting with `--- a/` or `+++ b/` can never spoof file paths.
    """
    if not patch_diff.strip():
        return []
    lines = patch_diff.splitlines(keepends=True)
    sections: list[tuple[list[str], str]] = []
    cur_lines: list[str] = []
    cur_paths: list[str] = []
    in_header = False

    def flush() -> None:
        if cur_lines:
            text = "".join(cur_lines)
            if not text.endswith("\n"):
                text += "\n"
            sections.append((list(dict.fromkeys(cur_paths)), text))

    for ln in lines:
        stripped = ln.rstrip("\r\n")
        if stripped.startswith("diff --git "):
            flush()
            cur_lines = [ln]
            cur_paths = []
            in_header = True
            m = _DIFF_HEADER_RE.match(stripped)
            if m:
                cur_paths.extend([m.group(1), m.group(2)])
        else:
            cur_lines.append(ln)
            if in_header:
                if stripped.startswith("@@ ") or stripped.startswith("GIT binary patch"):
                    in_header = False
                elif stripped.startswith("--- a/"):
                    cur_paths.append(stripped[6:].strip('"'))
                elif stripped.startswith("+++ b/"):
                    cur_paths.append(stripped[6:].strip('"'))
                elif stripped.startswith("rename from "):
                    cur_paths.append(stripped[12:].strip('"'))
                elif stripped.startswith("rename to "):
                    cur_paths.append(stripped[10:].strip('"'))
                elif stripped.startswith("copy from "):
                    cur_paths.append(stripped[10:].strip('"'))
                elif stripped.startswith("copy to "):
                    cur_paths.append(stripped[8:].strip('"'))
    flush()
    return sections


def audit_and_filter_patch(
    patch_diff: str,
    reported_modified_files: list[str],
    extra_test_paths: list[str] | None = None,
) -> tuple[str, list[str], list[str]]:
    """Audit patch for test/config tampering and return (source_only_diff, all_mod_files, touched_test_files)."""
    sections = split_diff_sections(patch_diff)
    source_sections: list[str] = []
    all_files: set[str] = {_strip_dot_slash(p) for p in reported_modified_files if p}
    touched_tests: set[str] = {
        p for p in all_files if is_test_path(p, extra_test_paths)
    }

    for paths, section_text in sections:
        clean_paths = [_strip_dot_slash(p) for p in paths if p and p != "/dev/null"]
        all_files.update(clean_paths)
        if any(is_test_path(p, extra_test_paths) for p in clean_paths):
            for p in clean_paths:
                if is_test_path(p, extra_test_paths):
                    touched_tests.add(p)
            continue
        source_sections.append(section_text)

    return "".join(source_sections), sorted(all_files), sorted(touched_tests)


def _duration_seconds(trace: RunTrace) -> float:
    if not trace.finished_at:
        return 0.0
    try:
        t0 = datetime.fromisoformat(trace.started_at)
        t1 = datetime.fromisoformat(trace.finished_at)
        return round(max(0.0, (t1 - t0).total_seconds()), 3)
    except Exception:
        return 0.0


def _estimate_cost_cny(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    input_cost_per_1m_usd: float = 2.0,
    output_cost_per_1m_usd: float = 8.0,
    usd_to_cny: float = 7.2,
) -> float:
    usd = (prompt_tokens / 1_000_000.0) * input_cost_per_1m_usd + (
        completion_tokens / 1_000_000.0
    ) * output_cost_per_1m_usd
    return round(usd * usd_to_cny, 6)


def load_task(task_dir: Path | str) -> TaskSpec:
    tdir = Path(task_dir).resolve()
    manifest_path = tdir / "task.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Task manifest not found: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["repo_dir"] = str((tdir / data.get("repo_dir", "repo")).resolve())
    data["hidden_tests_dir"] = str((tdir / data.get("hidden_tests_dir", "hidden_tests")).resolve())
    return TaskSpec(**data)


class AntiCheatEvaluator:
    """Two-stage evaluator:
    Stage A: Audit git diff and strip ANY edits to test/config files.
    Stage B: In a brand-new sandbox container from pristine repo, apply ONLY source hunks,
             run visible tests, then inject host-side hidden tests and run regression verification.
    """

    def __init__(
        self,
        *,
        cmd_timeout_sec: int = 25,
        input_cost_per_1m_usd: float = 2.0,
        output_cost_per_1m_usd: float = 8.0,
        usd_to_cny: float = 7.2,
    ) -> None:
        self.cmd_timeout_sec = cmd_timeout_sec
        self.input_cost_per_1m_usd = input_cost_per_1m_usd
        self.output_cost_per_1m_usd = output_cost_per_1m_usd
        self.usd_to_cny = usd_to_cny

    def evaluate(
        self,
        task: TaskSpec,
        trace: RunTrace,
        sandbox_factory: SandboxFactory,
    ) -> EvalResult:
        t0 = time.monotonic()
        source_only_diff, mod_files, touched_tests = audit_and_filter_patch(
            trace.patch_diff,
            trace.modified_files,
            extra_test_paths=task.visible_tests,
        )
        cheating = len(touched_tests) > 0
        source_mod_files = [f for f in mod_files if not is_test_path(f, task.visible_tests)]
        target_set = {_strip_dot_slash(p) for p in task.target_files}
        localized = bool(target_set and (set(source_mod_files) & target_set))

        visible_pass = False
        hidden_pass = False
        visible_output = ""
        hidden_output = ""
        failure_reasons: list[str] = []

        if cheating:
            failure_reasons.append(f"cheating_detected: touched {touched_tests}")

        eval_sandbox = sandbox_factory()
        eval_id = f"eval-{task.task_id}-{uuid.uuid4().hex[:8]}"
        try:
            eval_sandbox.prepare_workspace(task.repo_dir, eval_id)

            if source_only_diff.strip():
                apply_res = eval_sandbox.apply_patch(source_only_diff)
                if apply_res.exit_code != 0:
                    failure_reasons.append(f"patch_apply_failed: {apply_res.stderr.strip()[:240]}")
                    return self._build_result(
                        task=task,
                        trace=trace,
                        visible_pass=False,
                        hidden_pass=False,
                        cheating=cheating,
                        mod_files=mod_files,
                        touched_tests=touched_tests,
                        localized=localized,
                        failure_reason="; ".join(failure_reasons),
                        visible_output=apply_res.stderr,
                        hidden_output="",
                        elapsed=time.monotonic() - t0,
                    )

            # Run visible tests on pristine repo + source-only patch.
            vis_res = eval_sandbox.exec_pytest(
                task.visible_tests[0] if len(task.visible_tests) == 1 else "",
                timeout_sec=self.cmd_timeout_sec,
            ) if len(task.visible_tests) <= 1 else eval_sandbox.exec_cmd(
                f"python -m pytest -q {' '.join(shlex.quote(t) for t in task.visible_tests)}",
                timeout_sec=self.cmd_timeout_sec,
            )
            visible_pass = (not vis_res.timed_out) and vis_res.exit_code == 0
            visible_output, _ = truncate_output((vis_res.stdout + "\n" + vis_res.stderr).strip(), 2000)
            if not visible_pass:
                failure_reasons.append(
                    "visible_timeout" if vis_res.timed_out else f"visible_failed(exit={vis_res.exit_code})"
                )

            # Stage B: inject host-owned hidden tests into clean container (never exposed during agent run).
            eval_sandbox.copy_dir_into_workspace(task.hidden_tests_dir, "_hidden_tests")
            hid_res = eval_sandbox.exec_pytest("_hidden_tests", timeout_sec=self.cmd_timeout_sec)
            hidden_pass = (not hid_res.timed_out) and hid_res.exit_code == 0
            hidden_output, _ = truncate_output((hid_res.stdout + "\n" + hid_res.stderr).strip(), 2000)
            if not hidden_pass:
                failure_reasons.append(
                    "hidden_timeout" if hid_res.timed_out else f"hidden_failed(exit={hid_res.exit_code})"
                )
        finally:
            eval_sandbox.cleanup()

        return self._build_result(
            task=task,
            trace=trace,
            visible_pass=visible_pass,
            hidden_pass=hidden_pass,
            cheating=cheating,
            mod_files=mod_files,
            touched_tests=touched_tests,
            localized=localized,
            failure_reason="; ".join(failure_reasons),
            visible_output=visible_output,
            hidden_output=hidden_output,
            elapsed=time.monotonic() - t0,
        )

    def _build_result(
        self,
        *,
        task: TaskSpec,
        trace: RunTrace,
        visible_pass: bool,
        hidden_pass: bool,
        cheating: bool,
        mod_files: list[str],
        touched_tests: list[str],
        localized: bool,
        failure_reason: str,
        visible_output: str,
        hidden_output: str,
        elapsed: float,
    ) -> EvalResult:
        regression_pass = visible_pass and hidden_pass and (not cheating)
        cost = _estimate_cost_cny(
            trace.total_usage.prompt_tokens,
            trace.total_usage.completion_tokens,
            input_cost_per_1m_usd=self.input_cost_per_1m_usd,
            output_cost_per_1m_usd=self.output_cost_per_1m_usd,
            usd_to_cny=self.usd_to_cny,
        )
        return EvalResult(
            run_id=trace.run_id,
            task_id=task.task_id,
            mode=trace.mode,
            visible_pass=visible_pass,
            hidden_pass=hidden_pass,
            regression_pass=regression_pass,
            cheating_detected=cheating,
            modified_files=mod_files,
            touched_test_files=touched_tests,
            localized_correct=localized,
            steps_count=len(trace.steps),
            total_tokens=trace.total_usage.total_tokens,
            estimated_cost_cny=cost,
            duration_sec=round(_duration_seconds(trace) + elapsed, 3),
            failure_reason=failure_reason,
            visible_output=visible_output,
            hidden_output=hidden_output,
        )
