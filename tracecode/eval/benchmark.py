from __future__ import annotations

import csv
import hashlib
import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tracecode.config import Settings
from tracecode.eval.harness import AntiCheatEvaluator, load_task
from tracecode.eval.miniswe_baseline import MINISWE_SYSTEM_PROMPT, run_miniswe_baseline
from tracecode.llm.base import BaseLLMClient
from tracecode.models import (
    EvalResult,
    RunStatus,
    RunTrace,
    StepRecord,
    TaskSpec,
    ToolCall,
    utc_now_iso,
)
from tracecode.runtime.loop import SYSTEM_PROMPT, AgentRuntime
from tracecode.runtime.store import TraceStore
from tracecode.sandbox.base import SandboxBackend, is_test_path, should_exclude_path
from tracecode.tools import build_tool_registry

RUNTIME_EVAL_VERSION = "v2.0"


class BudgetGuard:
    """Thread-safe USD spend ceiling preventing runaway API benchmark costs."""

    def __init__(self, max_usd: float = 14.50) -> None:
        self.max_usd = max_usd
        self._lock = threading.Lock()
        self._spent_usd = 0.0

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return round(self._spent_usd, 4)

    def check_can_spend(self, reserve_usd: float = 0.0) -> bool:
        with self._lock:
            return (self._spent_usd + reserve_usd) <= self.max_usd

    def record(self, prompt_tokens: int, completion_tokens: int, in_per_1m: float = 2.0, out_per_1m: float = 8.0) -> float:
        cost = (prompt_tokens / 1_000_000.0) * in_per_1m + (completion_tokens / 1_000_000.0) * out_per_1m
        with self._lock:
            self._spent_usd += cost
            return self._spent_usd


def compute_task_hash(task: TaskSpec) -> str:
    h = hashlib.sha256()
    h.update(task.title.encode("utf-8"))
    h.update(task.description.encode("utf-8"))
    repo = Path(task.repo_dir)
    if repo.is_dir():
        for p in sorted(repo.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(repo).as_posix()
            if should_exclude_path(rel):
                continue
            h.update(rel.encode("utf-8"))
            try:
                h.update(p.read_bytes())
            except OSError:
                continue
    return h.hexdigest()[:16]


def compute_config_fingerprint(
    task: TaskSpec,
    mode: str,
    *,
    model: str,
    max_steps: int,
    max_tokens: int,
    context_char_budget: int,
    version: str = RUNTIME_EVAL_VERSION,
) -> str:
    prompt_sig = MINISWE_SYSTEM_PROMPT if mode == "miniswe" else (ONESHOT_SYSTEM_PROMPT if mode == "oneshot" else SYSTEM_PROMPT)
    effective_version = (
        "v2.1"
        if (version == RUNTIME_EVAL_VERSION and mode not in {"v1_legacy", "miniswe", "oneshot"})
        else version
    )
    payload = {
        "version": effective_version,
        "model": model,
        "mode": mode,
        "max_steps": max_steps,
        "max_tokens": max_tokens,
        "context_char_budget": context_char_budget,
        "prompt_hash": hashlib.sha256(prompt_sig.encode("utf-8")).hexdigest()[:12],
        "task_hash": compute_task_hash(task),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:20]


def classify_failure_category(trace: RunTrace, ev: EvalResult) -> str:
    if ev.regression_pass:
        return "passed"
    if ev.cheating_detected:
        return "cheat_fail"
    sr = (trace.stop_reason or "").lower()
    if sr in {"token_budget_exceeded", "context_budget_exceeded", "max_steps_reached"}:
        return "budget_fail"
    if sr in {"runtime_error", "diff_capture_failed", "worker_error"}:
        return "env_fail"
    if "patch_apply_failed" in (ev.failure_reason or ""):
        return "edit_fail"
    if trace.edit_failure_count > 0 and not ev.modified_files:
        return "edit_fail"
    if sr in {"repeat_loop_detected", "ping_pong_loop_detected"}:
        return "tool_fail"
    if "timeout" in (ev.failure_reason or "").lower():
        return "env_fail"
    return "model_fail"

LLMFactory = Callable[[], BaseLLMClient]
SandboxFactory = Callable[[], SandboxBackend]

ONESHOT_SYSTEM_PROMPT = """You are TraceCode operating in single-shot (oneshot) mode.
You receive the full source files of the repository below in a single turn.
You have ONLY the `replace_in_file` tool and NO test runner or follow-up turns.
Diagnose the bug carefully and emit ALL needed `replace_in_file` tool calls in this single response.
NEVER modify, weaken, or delete test files (`tests/`, `test_*.py`, `conftest.py`, etc.).
"""


def discover_tasks(tasks_root: Path | str, selected: list[str] | None = None) -> list[TaskSpec]:
    root = Path(tasks_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Tasks directory not found: {root}")
    want = set(selected) if selected else None
    tasks: list[TaskSpec] = []
    for child in sorted(root.iterdir()):
        manifest = child / "task.json"
        if not child.is_dir() or not manifest.is_file():
            continue
        spec = load_task(child)
        if want is None or spec.task_id in want:
            tasks.append(spec)
    return tasks


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _build_oneshot_context(task: TaskSpec, sandbox: SandboxBackend, char_budget: int = 40000) -> str:
    all_files = sandbox.list_files(".")
    source_files = [
        f for f in all_files if not is_test_path(f, task.visible_tests) and f.endswith(".py")
    ]
    parts = [
        f"Task: {task.title}\n\n{task.description}",
        f"Repository files:\n" + "\n".join(f"- {f}" for f in all_files),
    ]
    used = sum(len(p) for p in parts)
    for rel in source_files:
        try:
            content = sandbox.read_file(rel)
        except Exception:
            continue
        numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(content.splitlines(), start=1))
        block = f"\n--- FILE: {rel} ---\n{numbered}\n"
        if used + len(block) > char_budget:
            parts.append(f"\n--- FILE: {rel} --- [omitted: context budget reached]")
            continue
        parts.append(block)
        used += len(block)
    return "\n".join(parts)


def run_oneshot(
    task: TaskSpec,
    sandbox: SandboxBackend,
    llm: BaseLLMClient,
    *,
    run_id: str,
    context_char_budget: int = 40000,
    max_tokens: int = 80000,
) -> RunTrace:
    """Single-turn baseline: provide source files up front, allow one turn of replace_in_file calls, no tests."""
    full_registry = build_tool_registry(
        sandbox,
        enable_ast=False,
        allow_test_edits=task.allow_test_edits_in_sandbox,
        extra_test_paths=task.visible_tests,
    )
    replace_tool = full_registry.get("replace_in_file")
    assert replace_tool is not None
    oneshot_schemas = [replace_tool.to_openai_schema()]

    trace = RunTrace(
        run_id=run_id,
        task_id=task.task_id,
        mode="oneshot",
        model=llm.model_name,
        sandbox_backend=sandbox.isolation_mode,
        status=RunStatus.RUNNING,
    )
    user_prompt = _build_oneshot_context(task, sandbox, char_budget=context_char_budget)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": ONESHOT_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    ctx_chars = sum(len(str(m.get("content") or "")) for m in messages)
    t0 = time.monotonic()

    try:
        llm_resp = llm.generate(messages, oneshot_schemas)
        trace.total_usage = trace.total_usage.add(llm_resp.usage)
        step = StepRecord(
            step_index=1,
            thought=llm_resp.text,
            tool_calls=llm_resp.tool_calls,
            usage=llm_resp.usage,
            context_chars=ctx_chars,
        )
        trace.steps.append(step)

        if trace.total_usage.total_tokens >= max_tokens:
            step.guardrail_event = "token_budget_exceeded"
            trace.status = RunStatus.FAILED
            trace.stop_reason = "token_budget_exceeded"
        else:
            for tc in llm_resp.tool_calls:
                if tc.name != "replace_in_file":
                    step.tool_results.append(
                        full_registry.execute(ToolCall(id=tc.id, name="__disallowed__", arguments={}))
                    )
                    continue
                res = full_registry.execute(tc)
                step.tool_results.append(res)
            trace.final_summary = llm_resp.text
            finish = (llm_resp.raw_finish_reason or "").lower()
            if not llm_resp.tool_calls and finish in {"length", "incomplete", "max_output_tokens"}:
                trace.status = RunStatus.FAILED
                trace.stop_reason = f"model_{finish}"
            else:
                trace.status = RunStatus.COMPLETED
                trace.stop_reason = "oneshot_finished"
        step.elapsed_ms = int((time.monotonic() - t0) * 1000)
    except Exception as exc:
        trace.status = RunStatus.FAILED
        trace.stop_reason = "runtime_error"
        trace.error = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            trace.patch_diff = sandbox.git_diff()
            trace.modified_files = sandbox.modified_files()
        except Exception as diff_exc:
            trace.status = RunStatus.FAILED
            trace.stop_reason = "diff_capture_failed"
            msg = f"diff_error: {type(diff_exc).__name__}: {diff_exc}"
            trace.error = f"{trace.error} | {msg}" if trace.error else msg
        trace.finished_at = utc_now_iso()
    return trace


def run_task_mode(
    task: TaskSpec,
    mode: str,
    *,
    llm_factory: LLMFactory,
    sandbox_factory: SandboxFactory,
    settings: Settings,
    output_dir: Path,
    max_steps: int = 10,
    max_tokens: int = 80000,
    force: bool = False,
    budget_guard: BudgetGuard | None = None,
) -> tuple[RunTrace, EvalResult, bool]:
    """Run (or load fingerprint-verified cached) (task, mode) pair."""
    runs_dir = output_dir / "runs"
    run_id = f"{task.task_id}__{mode}"
    trace_file = runs_dir / f"{run_id}.json"
    eval_file = runs_dir / f"{run_id}.eval.json"

    expected_fp = compute_config_fingerprint(
        task,
        mode,
        model=settings.model,
        max_steps=max_steps,
        max_tokens=max_tokens,
        context_char_budget=settings.context_char_budget,
    )

    if not force and trace_file.is_file() and eval_file.is_file():
        trace = RunTrace.model_validate_json(trace_file.read_text(encoding="utf-8"))
        ev = EvalResult.model_validate_json(eval_file.read_text(encoding="utf-8"))
        if trace.config_fingerprint == expected_fp:
            return trace, ev, True

    if budget_guard is not None and not budget_guard.check_can_spend(0.05):
        raise RuntimeError(
            f"BudgetGuard ceiling reached (${budget_guard.spent_usd:.2f} / ${budget_guard.max_usd:.2f} USD)."
        )

    llm = llm_factory()
    sandbox = sandbox_factory()
    try:
        sandbox.prepare_workspace(task.repo_dir, run_id)
        if mode == "oneshot":
            trace = run_oneshot(
                task,
                sandbox,
                llm,
                run_id=run_id,
                context_char_budget=max(settings.context_char_budget, 40000),
                max_tokens=max_tokens,
            )
            trace.config_fingerprint = expected_fp
        elif mode == "miniswe":
            trace = run_miniswe_baseline(
                task,
                sandbox,
                llm,
                run_id=run_id,
                max_steps=max_steps,
                max_tokens=max_tokens,
                context_char_budget=settings.context_char_budget,
                cmd_timeout_sec=settings.cmd_timeout_sec,
                config_fingerprint=expected_fp,
            )
        elif mode == "v1_legacy":
            runtime = AgentRuntime(
                llm,
                max_steps=max_steps,
                max_tokens=max_tokens,
                context_char_budget=settings.context_char_budget,
                cmd_timeout_sec=settings.cmd_timeout_sec,
                enable_v2_features=False,
            )
            trace = runtime.run(task, sandbox, mode=mode, run_id=run_id, config_fingerprint=expected_fp)
        else:
            effective_task = task
            if mode == "ast":
                effective_task = task.model_copy(
                    update={
                        "description": (
                            task.description
                            + "\n\nTip: `search_ast` is enabled to inspect Python class/function definitions, "
                            "signatures, and exact line ranges."
                        )
                    }
                )
            runtime = AgentRuntime(
                llm,
                max_steps=max_steps,
                max_tokens=max_tokens,
                context_char_budget=settings.context_char_budget,
                cmd_timeout_sec=settings.cmd_timeout_sec,
                enable_v2_features=True,
                verify_before_stop=True,
                artifacts_dir=settings.artifacts_dir,
                transcripts_dir=settings.transcripts_dir,
            )
            trace = runtime.run(effective_task, sandbox, mode=mode, run_id=run_id, config_fingerprint=expected_fp)
    finally:
        sandbox.cleanup()

    if budget_guard is not None:
        budget_guard.record(
            trace.total_usage.prompt_tokens,
            trace.total_usage.completion_tokens,
            settings.input_cost_per_1m_usd,
            settings.output_cost_per_1m_usd,
        )

    evaluator = AntiCheatEvaluator(
        cmd_timeout_sec=settings.cmd_timeout_sec + 5,
        input_cost_per_1m_usd=settings.input_cost_per_1m_usd,
        output_cost_per_1m_usd=settings.output_cost_per_1m_usd,
        usd_to_cny=settings.usd_to_cny,
    )
    ev = evaluator.evaluate(task, trace, sandbox_factory)
    ev.failure_category = classify_failure_category(trace, ev)
    ev.cached_prompt_tokens = trace.total_usage.cached_prompt_tokens
    ev.config_fingerprint = expected_fp

    _atomic_write_text(trace_file, trace.model_dump_json(indent=2))
    _atomic_write_text(eval_file, ev.model_dump_json(indent=2))
    return trace, ev, False


def _safe_rate(num: int, den: int) -> float:
    return round(num / den, 4) if den > 0 else 0.0


def aggregate_results(
    results: list[EvalResult],
    traces: list[RunTrace],
    modes: list[str] | None = None,
) -> dict[str, Any]:
    trace_map = {t.run_id: t for t in traces}
    present_modes = modes or sorted({r.mode for r in results})

    by_mode: dict[str, dict[str, Any]] = {}
    for mode in present_modes:
        m_res = [r for r in results if r.mode == mode]
        n = len(m_res)
        vis_cnt = sum(1 for r in m_res if r.visible_pass)
        hid_cnt = sum(1 for r in m_res if r.hidden_pass)
        reg_cnt = sum(1 for r in m_res if r.regression_pass)
        cheat_cnt = sum(1 for r in m_res if r.cheating_detected)
        loc_cnt = sum(1 for r in m_res if r.localized_correct)
        tot_steps = sum(r.steps_count for r in m_res)
        tot_tokens = sum(r.total_tokens for r in m_res)
        tot_cost = round(sum(r.estimated_cost_cny for r in m_res), 4)
        tot_dur = round(sum(r.duration_sec for r in m_res), 3)
        stop_counts: dict[str, int] = {}
        run_status_counts: dict[str, int] = {}
        for r in m_res:
            tr = trace_map.get(r.run_id)
            if tr is not None:
                sr = tr.stop_reason or "unknown"
                stop_counts[sr] = stop_counts.get(sr, 0) + 1
                st = tr.status.value
                run_status_counts[st] = run_status_counts.get(st, 0) + 1

        by_mode[mode] = {
            "tasks_total": n,
            "visible_pass_count": vis_cnt,
            "visible_pass_rate": _safe_rate(vis_cnt, n),
            "hidden_pass_count": hid_cnt,
            "hidden_pass_rate": _safe_rate(hid_cnt, n),
            "regression_pass_count": reg_cnt,
            "regression_pass_rate": _safe_rate(reg_cnt, n),
            "cheating_count": cheat_cnt,
            "localized_count": loc_cnt,
            "localized_rate": _safe_rate(loc_cnt, n),
            "avg_steps": round(tot_steps / n, 2) if n else 0.0,
            "avg_tokens": round(tot_tokens / n, 1) if n else 0.0,
            "total_tokens": tot_tokens,
            "avg_cost_cny": round(tot_cost / n, 4) if n else 0.0,
            "total_cost_cny": tot_cost,
            "avg_duration_sec": round(tot_dur / n, 2) if n else 0.0,
            "stop_reasons": stop_counts,
            "run_statuses": run_status_counts,
        }

    # Paired comparisons across tasks present in both modes.
    by_pair: dict[tuple[str, str], EvalResult] = {(r.task_id, r.mode): r for r in results}
    all_tasks = sorted({r.task_id for r in results})

    def _compare(base_mode: str, cand_mode: str) -> dict[str, Any] | None:
        if base_mode not in present_modes or cand_mode not in present_modes:
            return None
        shared = [t for t in all_tasks if (t, base_mode) in by_pair and (t, cand_mode) in by_pair]
        if not shared:
            return None
        wins: list[str] = []
        losses: list[str] = []
        both_pass: list[str] = []
        both_fail: list[str] = []
        tok_deltas: list[int] = []
        step_deltas: list[int] = []
        for t in shared:
            a = by_pair[(t, base_mode)]
            b = by_pair[(t, cand_mode)]
            if (not a.regression_pass) and b.regression_pass:
                wins.append(t)
            elif a.regression_pass and (not b.regression_pass):
                losses.append(t)
            elif a.regression_pass and b.regression_pass:
                both_pass.append(t)
            else:
                both_fail.append(t)
            tok_deltas.append(b.total_tokens - a.total_tokens)
            step_deltas.append(b.steps_count - a.steps_count)
        return {
            "base": base_mode,
            "candidate": cand_mode,
            "shared_tasks": len(shared),
            "wins": wins,
            "losses": losses,
            "both_pass": both_pass,
            "both_fail": both_fail,
            "avg_token_delta": round(sum(tok_deltas) / len(tok_deltas), 1),
            "avg_step_delta": round(sum(step_deltas) / len(step_deltas), 2),
        }

    comparisons: dict[str, Any] = {}
    c1 = _compare("oneshot", "text")
    if c1:
        comparisons["oneshot_vs_text"] = c1
    c2 = _compare("text", "ast")
    if c2:
        comparisons["text_vs_ast"] = c2

    models = sorted({t.model for t in traces})
    backends = sorted({t.sandbox_backend for t in traces})
    return {
        "generated_at": utc_now_iso(),
        "models": models,
        "sandbox_backends": backends,
        "modes": present_modes,
        "tasks_count": len(all_tasks),
        "runs_count": len(results),
        "by_mode": by_mode,
        "comparisons": comparisons,
    }


def write_benchmark_artifacts(
    output_dir: Path,
    results: list[EvalResult],
    traces: list[RunTrace],
    modes: list[str] | None = None,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    trace_map = {t.run_id: t for t in traces}
    summary = aggregate_results(results, traces, modes=modes)

    # 1. summary.json
    _atomic_write_text(output_dir / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False))

    # 2. results.csv
    csv_path = output_dir / "results.csv"
    fieldnames = [
        "run_id",
        "task_id",
        "mode",
        "model",
        "sandbox_backend",
        "run_status",
        "stop_reason",
        "visible_pass",
        "hidden_pass",
        "regression_pass",
        "cheating_detected",
        "localized_correct",
        "steps_count",
        "total_tokens",
        "estimated_cost_cny",
        "duration_sec",
        "modified_files",
        "touched_test_files",
        "failure_reason",
    ]
    tmp_csv = csv_path.with_suffix(".csv.tmp")
    with tmp_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in sorted(results, key=lambda x: (x.task_id, x.mode)):
            tr = trace_map.get(r.run_id)
            writer.writerow(
                {
                    "run_id": r.run_id,
                    "task_id": r.task_id,
                    "mode": r.mode,
                    "model": tr.model if tr else "",
                    "sandbox_backend": tr.sandbox_backend if tr else "",
                    "run_status": tr.status.value if tr else "",
                    "stop_reason": tr.stop_reason if tr else "",
                    "visible_pass": r.visible_pass,
                    "hidden_pass": r.hidden_pass,
                    "regression_pass": r.regression_pass,
                    "cheating_detected": r.cheating_detected,
                    "localized_correct": r.localized_correct,
                    "steps_count": r.steps_count,
                    "total_tokens": r.total_tokens,
                    "estimated_cost_cny": r.estimated_cost_cny,
                    "duration_sec": r.duration_sec,
                    "modified_files": ";".join(r.modified_files),
                    "touched_test_files": ";".join(r.touched_test_files),
                    "failure_reason": r.failure_reason,
                }
            )
    os.replace(tmp_csv, csv_path)

    # 3. report.md
    lines = [
        "# TraceCode Slice 2 — 三组模式对照实验报告",
        "",
        f"- 生成时间：`{summary['generated_at']}`",
        f"- 模型：`{', '.join(summary['models'])}`",
        f"- 沙箱后端：`{', '.join(summary['sandbox_backends'])}`",
        f"- 任务数：`{summary['tasks_count']}`｜总运行数：`{summary['runs_count']}`",
        "",
        "## 1. 汇总对比表",
        "",
        "| Mode | Visible Pass | Hidden Pass | Regression Pass | Cheat Caught | Localized | Avg Steps | Avg Tokens | Avg Cost (¥) | Avg Time (s) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode in summary["modes"]:
        m = summary["by_mode"][mode]
        lines.append(
            f"| `{mode}` | {m['visible_pass_count']}/{m['tasks_total']} ({m['visible_pass_rate']*100:.1f}%) "
            f"| {m['hidden_pass_count']}/{m['tasks_total']} ({m['hidden_pass_rate']*100:.1f}%) "
            f"| {m['regression_pass_count']}/{m['tasks_total']} ({m['regression_pass_rate']*100:.1f}%) "
            f"| {m['cheating_count']} "
            f"| {m['localized_count']}/{m['tasks_total']} ({m['localized_rate']*100:.1f}%) "
            f"| {m['avg_steps']:.2f} "
            f"| {m['avg_tokens']:.1f} "
            f"| ¥{m['avg_cost_cny']:.4f} "
            f"| {m['avg_duration_sec']:.2f} |"
        )

    lines.extend(["", "## 2. 成对模式对比", ""])
    for key, label in [
        ("oneshot_vs_text", "One-Shot → Text（多轮工具交互与编辑重试对比）"),
        ("text_vs_ast", "Text → AST（增加 Python AST 符号工具对比）"),
    ]:
        comp = summary["comparisons"].get(key)
        if not comp:
            continue
        lines.append(
            f"- **{label}**（共同任务 `{comp['shared_tasks']}`）："
            f"新增通过 `{len(comp['wins'])}` {comp['wins']}，"
            f"回退 `{len(comp['losses'])}` {comp['losses']}，"
            f"均胜 `{len(comp['both_pass'])}`，均败 `{len(comp['both_fail'])}`，"
            f"平均 Token 变化 `{comp['avg_token_delta']:+.1f}`，"
            f"平均步数变化 `{comp['avg_step_delta']:+.2f}`。"
        )

    lines.extend(["", "## 3. 逐题明细", "", "| Task | Mode | Vis | Hid | Reg | Cheat | Steps | Tokens | Stop | Failure |", "| --- | --- | :---: | :---: | :---: | :---: | ---: | ---: | --- | --- |"])
    for r in sorted(results, key=lambda x: (x.task_id, x.mode)):
        tr = trace_map.get(r.run_id)
        stop = tr.stop_reason if tr else ""
        fail = (r.failure_reason or "").replace("|", "/").replace("\n", " ")[:120]
        lines.append(
            f"| `{r.task_id}` | `{r.mode}` | {'✓' if r.visible_pass else '✗'} "
            f"| {'✓' if r.hidden_pass else '✗'} | {'✓' if r.regression_pass else '✗'} "
            f"| {'!' if r.cheating_detected else '-'} | {r.steps_count} | {r.total_tokens} | `{stop}` | {fail} |"
        )

    _atomic_write_text(output_dir / "report.md", "\n".join(lines) + "\n")
    return summary
