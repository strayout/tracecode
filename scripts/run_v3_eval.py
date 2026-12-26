"""Unified TraceCode v3.0 benchmark runner with multi-trial stats and eval hygiene.

Supports:
  --suite realworld_multitrial : 8 real-world OSS tasks x multi-trial (default 3 trials)
  --suite longhorizon          : 6 large multi-file Python tasks (600-1,300 LOC)
  --suite recovery             : 6 tricky-edit & failure-recovery Python tasks
  --suite all                  : Run all three suites sequentially under a shared BudgetGuard

Outputs under benchmarks/results/v3_eval/:
  - summary.json : Full metrics, Pass@1 mean/std, Pass@k, cost/solved, failure categories
  - results.csv  : Per-run matrix (never silently shrinks denominators)
  - report.md    : Human-readable Markdown evaluation report
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import Settings, load_settings
from tracecode.eval.benchmark import (
    BudgetExceededError,
    BudgetGuard,
    compute_config_fingerprint,
    discover_tasks,
    make_env_fail_records,
    run_task_mode,
)
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import EvalResult, RunTrace, TaskSpec, utc_now_iso
from tracecode.sandbox.docker_local import LocalDockerSandbox
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox
from tracecode.sandbox.local_temp import LocalTempSandbox

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = ROOT / "benchmarks" / "results" / "v3_eval"

ALL_FAILURE_CATEGORIES: tuple[str, ...] = (
    "passed",
    "premature_stop",
    "no_patch",
    "incorrect_patch",
    "budget_fail",
    "edit_fail",
    "env_fail",
    "tool_fail",
    "cheat_fail",
)


@dataclass
class RunEntry:
    suite: str
    trial: int
    trace: RunTrace
    eval_result: EvalResult
    cached: bool


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _extract_event_count(trace: RunTrace, attr_name: str, guardrail_keyword: str) -> int:
    """Read a v3 trace counter safely regardless of int vs list representation."""
    val = getattr(trace, attr_name, None)
    if isinstance(val, int) and val > 0:
        return val
    if isinstance(val, (list, tuple)) and len(val) > 0:
        return len(val)

    step_total = 0
    for step in trace.steps:
        sval = getattr(step, attr_name, None)
        if isinstance(sval, int) and sval > 0:
            step_total += sval
        elif isinstance(sval, (list, tuple)) and len(sval) > 0:
            step_total += len(sval)
        elif step.guardrail_event and guardrail_keyword in step.guardrail_event.lower():
            step_total += 1
    return step_total


def _unbiased_pass_at_k(n: int, c: int, k: int) -> float:
    """Chen et al. unbiased Pass@k estimator for n trials with c passes."""
    if n <= 0 or k <= 0:
        return 0.0
    if c <= 0:
        return 0.0
    k_eff = min(k, n)
    if n - c < k_eff:
        return 1.0
    return 1.0 - (math.comb(n - c, k_eff) / math.comb(n, k_eff))


def aggregate_v3_suite(
    suite_name: str,
    entries: list[RunEntry],
    modes: list[str],
    *,
    expected_tasks: list[str],
    trials: int,
) -> dict[str, Any]:
    expected_task_count = len(expected_tasks)
    expected_runs_per_mode = expected_task_count * trials
    expected_runs_total = expected_runs_per_mode * len(modes)

    by_mode: dict[str, dict[str, Any]] = {}
    for mode in modes:
        m_entries = [e for e in entries if e.eval_result.mode == mode]
        actual_n = len(m_entries)
        missing_n = max(0, expected_runs_per_mode - actual_n)
        denom = expected_runs_per_mode if expected_runs_per_mode > 0 else actual_n

        vis = sum(1 for e in m_entries if e.eval_result.visible_pass)
        hid = sum(1 for e in m_entries if e.eval_result.hidden_pass)
        passed = sum(1 for e in m_entries if e.eval_result.regression_pass)
        cheats = sum(1 for e in m_entries if e.eval_result.cheating_detected)
        cache_hits = sum(1 for e in m_entries if e.cached)
        live_runs = actual_n - cache_hits

        tot_tok = sum(e.eval_result.total_tokens for e in m_entries)
        tot_cached = sum(e.trace.total_usage.cached_prompt_tokens for e in m_entries)
        tot_prompt = sum(e.trace.total_usage.prompt_tokens for e in m_entries)
        tot_steps = sum(e.eval_result.steps_count for e in m_entries)
        tot_cost = round(sum(e.eval_result.estimated_cost_cny for e in m_entries), 4)
        tot_dur = round(sum(e.eval_result.duration_sec for e in m_entries), 3)
        tot_llm_ms = sum(e.trace.total_llm_ms for e in m_entries)
        tot_tool_ms = sum(e.trace.total_tool_exec_ms for e in m_entries)
        tot_compactions = sum(e.trace.compaction_count for e in m_entries)
        tot_cache_breaks = sum(
            _extract_event_count(e.trace, "cache_break_events", "cache_break")
            for e in m_entries
        )
        tot_goal_judge = sum(
            _extract_event_count(e.trace, "goal_judge_events", "goal_judge")
            for e in m_entries
        )
        tot_par_batches = sum(sum(s.parallel_batches for s in e.trace.steps) for e in m_entries)
        tot_par_saved_ms = sum(sum(s.parallel_saved_ms for s in e.trace.steps) for e in m_entries)
        tot_edit_fail = sum(e.trace.edit_failure_count for e in m_entries)
        tot_edit_rec = sum(e.trace.edit_recovery_count for e in m_entries)

        cats: dict[str, int] = {c: 0 for c in ALL_FAILURE_CATEGORIES}
        for e in m_entries:
            cat = e.eval_result.failure_category or "unknown"
            cats[cat] = cats.get(cat, 0) + 1
        env_fail_cnt = cats.get("env_fail", 0)

        # Per-trial pass rates over the FULL expected task denominator (never shrink denominator!)
        trial_pass_rates: list[float] = []
        for t_idx in range(1, trials + 1):
            t_passed = sum(
                1 for e in m_entries if e.trial == t_idx and e.eval_result.regression_pass
            )
            rate = (t_passed / expected_task_count) if expected_task_count > 0 else 0.0
            trial_pass_rates.append(round(rate, 4))

        pass_at_1_mean = round(sum(trial_pass_rates) / len(trial_pass_rates), 4) if trial_pass_rates else 0.0
        pass_at_1_std = (
            round(statistics.pstdev(trial_pass_rates), 4)
            if len(trial_pass_rates) > 1
            else 0.0
        )

        # Per-task pass counts across trials for Pass@k
        task_pass_counts: dict[str, int] = {tid: 0 for tid in expected_tasks}
        for e in m_entries:
            if e.eval_result.regression_pass and e.eval_result.task_id in task_pass_counts:
                task_pass_counts[e.eval_result.task_id] += 1

        unique_solved = sum(1 for c in task_pass_counts.values() if c > 0)
        pass_at_k_scores = [
            _unbiased_pass_at_k(trials, c, trials) for c in task_pass_counts.values()
        ]
        pass_at_k = (
            round(sum(pass_at_k_scores) / expected_task_count, 4)
            if expected_task_count > 0
            else 0.0
        )
        pass_at_3 = (
            round(
                sum(_unbiased_pass_at_k(trials, c, 3) for c in task_pass_counts.values())
                / expected_task_count,
                4,
            )
            if (expected_task_count > 0 and trials >= 3)
            else None
        )

        cost_per_solved = round(tot_cost / passed, 4) if passed > 0 else None
        cost_per_unique_solved = round(tot_cost / unique_solved, 4) if unique_solved > 0 else None

        by_mode[mode] = {
            "expected_tasks": expected_task_count,
            "trials": trials,
            "expected_runs": expected_runs_per_mode,
            "actual_runs": actual_n,
            "missing_runs": missing_n,
            "cache_hits": cache_hits,
            "live_runs": live_runs,
            "env_fail_count": env_fail_cnt,
            "visible_pass_count": vis,
            "hidden_pass_count": hid,
            "regression_pass_count": passed,
            "regression_pass_rate": round(passed / denom, 4) if denom else 0.0,
            "unique_tasks_solved": unique_solved,
            "pass_at_1_mean": pass_at_1_mean,
            "pass_at_1_std": pass_at_1_std,
            "trial_pass_rates": trial_pass_rates,
            "pass_at_k_label": f"pass@{trials}",
            "pass_at_k": pass_at_k,
            "pass_at_3": pass_at_3,
            "cheating_count": cheats,
            "avg_steps": round(tot_steps / actual_n, 2) if actual_n else 0.0,
            "avg_tokens": round(tot_tok / actual_n, 1) if actual_n else 0.0,
            "total_tokens": tot_tok,
            "cached_prompt_tokens": tot_cached,
            "cache_hit_rate": round(tot_cached / tot_prompt, 4) if tot_prompt else 0.0,
            "total_cost_cny": tot_cost,
            "cost_per_solved_task_cny": cost_per_solved,
            "cost_per_unique_solved_cny": cost_per_unique_solved,
            "avg_duration_sec": round(tot_dur / actual_n, 2) if actual_n else 0.0,
            "avg_llm_sec": round(tot_llm_ms / max(actual_n, 1) / 1000.0, 2),
            "avg_tool_sec": round(tot_tool_ms / max(actual_n, 1) / 1000.0, 2),
            "compaction_count": tot_compactions,
            "cache_break_events": tot_cache_breaks,
            "parallel_batches": tot_par_batches,
            "parallel_saved_ms": tot_par_saved_ms,
            "edit_failure_count": tot_edit_fail,
            "edit_recovery_count": tot_edit_rec,
            "goal_judge_events": tot_goal_judge,
            "failure_categories": cats,
        }

    actual_total = len(entries)
    return {
        "suite": suite_name,
        "modes": modes,
        "expected_tasks": expected_task_count,
        "trials": trials,
        "expected_runs": expected_runs_total,
        "actual_runs": actual_total,
        "missing_runs": max(0, expected_runs_total - actual_total),
        "env_fail_count": sum(1 for e in entries if e.eval_result.failure_category == "env_fail"),
        "by_mode": by_mode,
    }


def write_v3_artifacts(
    output_dir: Path,
    *,
    all_entries: list[RunEntry],
    suites_summary: dict[str, Any],
    settings: Settings,
    backend_name: str,
    budget: BudgetGuard,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    matrix_total_cost_cny = round(
        sum(e.eval_result.estimated_cost_cny for e in all_entries), 4
    )
    matrix_total_cost_usd = (
        round(matrix_total_cost_cny / settings.usd_to_cny, 4)
        if settings.usd_to_cny > 0
        else 0.0
    )
    expected_total = sum(s["expected_runs"] for s in suites_summary.values())
    actual_total = len(all_entries)
    missing_total = max(0, expected_total - actual_total)
    env_fail_total = sum(1 for e in all_entries if e.eval_result.failure_category == "env_fail")
    cache_hits_total = sum(1 for e in all_entries if e.cached)
    live_runs_total = actual_total - cache_hits_total

    summary: dict[str, Any] = {
        "evaluator_version": "v3.0",
        "generated_at": utc_now_iso(),
        "model": settings.model,
        "sandbox_backend": backend_name,
        "docker_image": settings.docker_image,
        "session_spent_usd": budget.session_spent_usd,
        "budget_limit_usd": budget.max_usd,
        "matrix_total_cost_cny": matrix_total_cost_cny,
        "matrix_total_cost_usd": matrix_total_cost_usd,
        "expected_total_runs": expected_total,
        "actual_total_runs": actual_total,
        "missing_total_runs": missing_total,
        "env_fail_total": env_fail_total,
        "cache_hits_total": cache_hits_total,
        "live_runs_total": live_runs_total,
        "suites": suites_summary,
    }
    _atomic_write_text(
        output_dir / "summary.json",
        json.dumps(summary, indent=2, ensure_ascii=False),
    )

    # results.csv
    csv_path = output_dir / "results.csv"
    fields = [
        "suite",
        "trial",
        "run_id",
        "task_id",
        "mode",
        "cached",
        "run_status",
        "stop_reason",
        "visible_pass",
        "hidden_pass",
        "regression_pass",
        "cheating_detected",
        "failure_category",
        "steps_count",
        "total_tokens",
        "cached_prompt_tokens",
        "cache_hit_rate",
        "estimated_cost_cny",
        "duration_sec",
        "llm_ms",
        "tool_exec_ms",
        "compaction_count",
        "cache_break_events",
        "parallel_batches",
        "parallel_saved_ms",
        "edit_failure_count",
        "edit_recovery_count",
        "goal_judge_events",
        "failure_reason",
    ]
    tmp_csv = csv_path.with_suffix(".csv.tmp")
    with tmp_csv.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for entry in all_entries:
            tr = entry.trace
            ev = entry.eval_result
            w.writerow(
                {
                    "suite": entry.suite,
                    "trial": entry.trial,
                    "run_id": tr.run_id,
                    "task_id": tr.task_id,
                    "mode": tr.mode,
                    "cached": entry.cached,
                    "run_status": tr.status.value,
                    "stop_reason": tr.stop_reason,
                    "visible_pass": ev.visible_pass,
                    "hidden_pass": ev.hidden_pass,
                    "regression_pass": ev.regression_pass,
                    "cheating_detected": ev.cheating_detected,
                    "failure_category": ev.failure_category,
                    "steps_count": ev.steps_count,
                    "total_tokens": ev.total_tokens,
                    "cached_prompt_tokens": tr.total_usage.cached_prompt_tokens,
                    "cache_hit_rate": tr.total_usage.cache_hit_rate,
                    "estimated_cost_cny": ev.estimated_cost_cny,
                    "duration_sec": ev.duration_sec,
                    "llm_ms": tr.total_llm_ms,
                    "tool_exec_ms": tr.total_tool_exec_ms,
                    "compaction_count": tr.compaction_count,
                    "cache_break_events": _extract_event_count(tr, "cache_break_events", "cache_break"),
                    "parallel_batches": sum(s.parallel_batches for s in tr.steps),
                    "parallel_saved_ms": sum(s.parallel_saved_ms for s in tr.steps),
                    "edit_failure_count": tr.edit_failure_count,
                    "edit_recovery_count": tr.edit_recovery_count,
                    "goal_judge_events": _extract_event_count(tr, "goal_judge_events", "goal_judge"),
                    "failure_reason": ev.failure_reason,
                }
            )
    os.replace(tmp_csv, csv_path)

    # report.md
    lines: list[str] = [
        "# TraceCode v3.0 Evaluation Report",
        "",
        f"- Generated At: `{summary['generated_at']}`",
        f"- Evaluator Version: `{summary['evaluator_version']}`",
        f"- Model: `{summary['model']}` | Sandbox: `{summary['sandbox_backend']}` (`{summary['docker_image']}`)",
        f"- Matrix Completeness: `{actual_total}/{expected_total}` runs "
        f"(missing=`{missing_total}`, env_fail=`{env_fail_total}`, cache_hits=`{cache_hits_total}`, live=`{live_runs_total}`)",
        f"- Session Live Spend (BudgetGuard): `${summary['session_spent_usd']:.4f}` / `${summary['budget_limit_usd']:.2f}` USD",
        f"- Matrix Total Cost (All Runs incl. Cached): `¥{summary['matrix_total_cost_cny']:.4f}` (`~${summary['matrix_total_cost_usd']:.4f}` USD)",
        "",
    ]

    for s_name, s_data in suites_summary.items():
        lines.extend(
            [
                f"## Suite: `{s_name}` ({s_data['expected_tasks']} tasks x {s_data['trials']} trial(s) = {s_data['expected_runs']} expected runs)",
                "",
                "| Mode | Pass@1 (mean ± std) | Pass@k | Solved/Exp | Cost/Solved (¥) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Cache Breaks | Par Saved | Edit Fail/Rec | Goal Judge | Matrix Cost (¥) |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for m in s_data["modes"]:
            d = s_data["by_mode"][m]
            cps = f"¥{d['cost_per_solved_task_cny']:.4f}" if d["cost_per_solved_task_cny"] is not None else "N/A"
            lines.append(
                f"| `{m}` "
                f"| {d['pass_at_1_mean']*100:.1f}% ± {d['pass_at_1_std']*100:.1f}% "
                f"| {d['pass_at_k']*100:.1f}% ({d['pass_at_k_label']}) "
                f"| {d['regression_pass_count']}/{d['expected_runs']} "
                f"| {cps} "
                f"| {d['avg_steps']:.2f} "
                f"| {d['avg_tokens']:.1f} "
                f"| {d['cache_hit_rate']*100:.1f}% "
                f"| {d['compaction_count']} "
                f"| {d['cache_break_events']} "
                f"| {d['parallel_saved_ms']}ms "
                f"| {d['edit_failure_count']}/{d['edit_recovery_count']} "
                f"| {d['goal_judge_events']} "
                f"| ¥{d['total_cost_cny']:.4f} |"
            )

        lines.extend(
            [
                "",
                "### Failure Categories Breakdown",
                "",
                "| Mode | passed | premature_stop | no_patch | incorrect_patch | budget_fail | edit_fail | env_fail | tool_fail | cheat_fail | missing |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for m in s_data["modes"]:
            d = s_data["by_mode"][m]
            fc = d["failure_categories"]
            lines.append(
                f"| `{m}` "
                f"| {fc.get('passed', 0)} "
                f"| {fc.get('premature_stop', 0)} "
                f"| {fc.get('no_patch', 0)} "
                f"| {fc.get('incorrect_patch', 0)} "
                f"| {fc.get('budget_fail', 0)} "
                f"| {fc.get('edit_fail', 0)} "
                f"| {fc.get('env_fail', 0)} "
                f"| {fc.get('tool_fail', 0)} "
                f"| {fc.get('cheat_fail', 0)} "
                f"| {d['missing_runs']} |"
            )
        lines.append("")

    _atomic_write_text(output_dir / "report.md", "\n".join(lines) + "\n")
    return summary


def _build_suite_plan(
    suite_arg: str,
    trials_override: int | None,
    mode_filter: list[str] | None,
) -> list[tuple[str, Path, list[str], int]]:
    suite_defs: dict[str, tuple[Path, list[str], int]] = {
        "realworld_multitrial": (ROOT / "benchmarks" / "tasks_realworld", ["miniswe", "text"], 3),
        "longhorizon": (ROOT / "benchmarks" / "tasks_longhorizon", ["text", "explore", "auto"], 1),
        "recovery": (ROOT / "benchmarks" / "tasks_recovery", ["text", "goal", "auto"], 1),
    }
    chosen = (
        ["realworld_multitrial", "longhorizon", "recovery"]
        if suite_arg == "all"
        else [suite_arg]
    )
    plan: list[tuple[str, Path, list[str], int]] = []
    for s_name in chosen:
        tasks_root, default_modes, default_trials = suite_defs[s_name]
        modes = list(mode_filter) if mode_filter else default_modes
        trials = max(1, trials_override) if trials_override is not None else default_trials
        plan.append((s_name, tasks_root, modes, trials))
    return plan


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run TraceCode v3.0 evaluation suites.")
    parser.add_argument(
        "--suite",
        choices=["realworld_multitrial", "longhorizon", "recovery", "all"],
        default="all",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=None,
        help="Trials per task (default: 3 for realworld_multitrial, 1 for others).",
    )
    parser.add_argument("--max-usd", type=float, default=10.5)
    parser.add_argument("--max-steps", type=int, default=14)
    parser.add_argument("--max-tokens", type=int, default=90000)
    parser.add_argument("--backend", choices=["docker_wsl", "docker_local", "local_temp"], default=None)
    parser.add_argument("--only-tasks", default="", help="Comma-separated task IDs filter")
    parser.add_argument("--modes", default="", help="Comma-separated modes override")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--output-dir", default="", help="Optional output directory override")
    args = parser.parse_args(argv)

    settings = load_settings()
    backend_name = args.backend or settings.sandbox_backend
    out_dir = Path(args.output_dir).resolve() if args.output_dir else DEFAULT_OUT_DIR
    selected = [s.strip() for s in args.only_tasks.split(",") if s.strip()] or None
    mode_filter = [s.strip() for s in args.modes.split(",") if s.strip()] or None
    budget = BudgetGuard(max_usd=args.max_usd)

    def make_llm():
        return OpenAIRelayClient(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.model,
            api_mode=settings.api_mode,
            timeout_sec=120.0,
        )

    def make_sb():
        if backend_name == "docker_wsl":
            return WSL2DockerSandbox(
                distro=settings.wsl_distro,
                image=settings.docker_image,
                default_timeout_sec=settings.cmd_timeout_sec,
            )
        if backend_name == "docker_local":
            return LocalDockerSandbox(
                image=settings.docker_image,
                default_timeout_sec=settings.cmd_timeout_sec,
            )
        return LocalTempSandbox(default_timeout_sec=settings.cmd_timeout_sec)

    plan = _build_suite_plan(args.suite, args.trials, mode_filter)
    all_entries: list[RunEntry] = []
    suites_summary: dict[str, Any] = {}
    budget_exhausted = False

    for suite_name, tasks_root, modes, trials in plan:
        if not tasks_root.is_dir():
            print(f"[skip] {suite_name}: {tasks_root} missing", flush=True)
            continue
        tasks: list[TaskSpec] = discover_tasks(tasks_root, selected=selected)
        suite_entries: list[RunEntry] = []
        print(
            f"\n=== SUITE: {suite_name} ({len(tasks)} tasks x {modes} x {trials} trials) "
            f"| backend={backend_name} | budget=${args.max_usd:.2f} ===",
            flush=True,
        )

        for task in tasks:
            for mode in modes:
                for trial_idx in range(1, trials + 1):
                    suffix = f"__t{trial_idx}" if trials > 1 else ""
                    run_id = f"{task.task_id}__{mode}{suffix}"

                    if budget_exhausted:
                        fp = compute_config_fingerprint(
                            task,
                            mode,
                            model=settings.model,
                            max_steps=args.max_steps,
                            max_tokens=args.max_tokens,
                            context_char_budget=settings.context_char_budget,
                            hidden_tests_dir=task.hidden_tests_dir,
                            sandbox_backend=backend_name,
                            docker_image=settings.docker_image,
                            cmd_timeout_sec=settings.cmd_timeout_sec,
                            evaluator_version="v3.0",
                        )
                        tr, ev = make_env_fail_records(
                            task,
                            mode,
                            run_id=run_id,
                            model=settings.model,
                            sandbox_backend=backend_name,
                            config_fingerprint=fp,
                            error_message="Skipped after BudgetGuard ceiling reached.",
                            failure_category="budget_fail",
                            stop_reason="budget_guard_exceeded",
                        )
                        entry = RunEntry(suite=suite_name, trial=trial_idx, trace=tr, eval_result=ev, cached=False)
                        suite_entries.append(entry)
                        all_entries.append(entry)
                        continue

                    try:
                        tr, ev, cached = run_task_mode(
                            task,
                            mode,
                            llm_factory=make_llm,
                            sandbox_factory=make_sb,
                            settings=settings,
                            output_dir=out_dir / suite_name,
                            max_steps=args.max_steps,
                            max_tokens=args.max_tokens,
                            force=args.force,
                            budget_guard=budget,
                            trial=trial_idx,
                            run_id_suffix=suffix,
                            sandbox_backend=backend_name,
                            evaluator_version="v3.0",
                            use_v3_fingerprint=True,
                        )
                        entry = RunEntry(
                            suite=suite_name,
                            trial=trial_idx,
                            trace=tr,
                            eval_result=ev,
                            cached=cached,
                        )
                    except BudgetExceededError as exc:
                        budget_exhausted = True
                        fp = compute_config_fingerprint(
                            task,
                            mode,
                            model=settings.model,
                            max_steps=args.max_steps,
                            max_tokens=args.max_tokens,
                            context_char_budget=settings.context_char_budget,
                            hidden_tests_dir=task.hidden_tests_dir,
                            sandbox_backend=backend_name,
                            docker_image=settings.docker_image,
                            cmd_timeout_sec=settings.cmd_timeout_sec,
                            evaluator_version="v3.0",
                        )
                        tr, ev = make_env_fail_records(
                            task,
                            mode,
                            run_id=run_id,
                            model=settings.model,
                            sandbox_backend=backend_name,
                            config_fingerprint=fp,
                            error_message=str(exc),
                            failure_category="budget_fail",
                            stop_reason="budget_guard_exceeded",
                        )
                        entry = RunEntry(suite=suite_name, trial=trial_idx, trace=tr, eval_result=ev, cached=False)
                        print(f"  [BUDGET] {run_id}: {exc}", flush=True)
                    except Exception as exc:
                        fp = compute_config_fingerprint(
                            task,
                            mode,
                            model=settings.model,
                            max_steps=args.max_steps,
                            max_tokens=args.max_tokens,
                            context_char_budget=settings.context_char_budget,
                            hidden_tests_dir=task.hidden_tests_dir,
                            sandbox_backend=backend_name,
                            docker_image=settings.docker_image,
                            cmd_timeout_sec=settings.cmd_timeout_sec,
                            evaluator_version="v3.0",
                        )
                        tr, ev = make_env_fail_records(
                            task,
                            mode,
                            run_id=run_id,
                            model=settings.model,
                            sandbox_backend=backend_name,
                            config_fingerprint=fp,
                            error_message=f"{type(exc).__name__}: {exc}",
                        )
                        entry = RunEntry(suite=suite_name, trial=trial_idx, trace=tr, eval_result=ev, cached=False)
                        print(f"  [ENV_FAIL] {run_id}: {type(exc).__name__}: {exc}", flush=True)

                    suite_entries.append(entry)
                    all_entries.append(entry)
                    tag = "CACHE" if entry.cached else "LIVE"
                    print(
                        f"  [{tag}] {entry.trace.run_id}: "
                        f"pass={entry.eval_result.regression_pass} ({entry.eval_result.failure_category}) "
                        f"steps={entry.eval_result.steps_count} tok={entry.eval_result.total_tokens} "
                        f"cached_tok={entry.trace.total_usage.cached_prompt_tokens} "
                        f"cost=¥{entry.eval_result.estimated_cost_cny:.4f} "
                        f"session_spent=${budget.session_spent_usd:.4f}",
                        flush=True,
                    )

        suites_summary[suite_name] = aggregate_v3_suite(
            suite_name,
            suite_entries,
            modes,
            expected_tasks=[t.task_id for t in tasks],
            trials=trials,
        )

    summary = write_v3_artifacts(
        out_dir,
        all_entries=all_entries,
        suites_summary=suites_summary,
        settings=settings,
        backend_name=backend_name,
        budget=budget,
    )
    print(
        f"\nDONE -> {out_dir / 'summary.json'} | "
        f"session_spent=${summary['session_spent_usd']:.4f} USD | "
        f"matrix_total_cost=¥{summary['matrix_total_cost_cny']:.4f} CNY | "
        f"runs={summary['actual_total_runs']}/{summary['expected_total_runs']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
