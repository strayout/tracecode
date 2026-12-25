"""Run TraceCode v2 benchmark suites with BudgetGuard and generate v2_eval artifacts.

Supports:
  --suite v2_stress   : 6-task V2 stress suite comparing v1_legacy vs text (V2)
  --suite realworld   : 8-task real-world OSS suite comparing miniswe vs text (V2)
  --suite both        : Run both suites sequentially under a shared USD BudgetGuard
  --max-usd 14.50     : Hard safety ceiling in USD
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.eval.benchmark import (
    BudgetGuard,
    discover_tasks,
    run_task_mode,
)
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import EvalResult, RunTrace, utc_now_iso
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox
from tracecode.sandbox.local_temp import LocalTempSandbox

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "benchmarks" / "results" / "v2_eval"


def _aggregate_suite(name: str, pairs: list[tuple[RunTrace, EvalResult]], modes: list[str]) -> dict[str, Any]:
    by_mode: dict[str, dict[str, Any]] = {}
    for m in modes:
        items = [(t, e) for t, e in pairs if e.mode == m]
        n = len(items)
        passed = sum(1 for _, e in items if e.regression_pass)
        vis = sum(1 for _, e in items if e.visible_pass)
        hid = sum(1 for _, e in items if e.hidden_pass)
        cheats = sum(1 for _, e in items if e.cheating_detected)
        tot_tok = sum(e.total_tokens for _, e in items)
        tot_cached = sum(t.total_usage.cached_prompt_tokens for t, _ in items)
        tot_prompt = sum(t.total_usage.prompt_tokens for t, _ in items)
        tot_steps = sum(e.steps_count for _, e in items)
        tot_cost = round(sum(e.estimated_cost_cny for _, e in items), 4)
        tot_dur = round(sum(e.duration_sec for _, e in items), 2)
        tot_llm_ms = sum(t.total_llm_ms for t, _ in items)
        tot_tool_ms = sum(t.total_tool_exec_ms for t, _ in items)
        tot_compactions = sum(t.compaction_count for t, _ in items)
        tot_par_batches = sum(sum(s.parallel_batches for s in t.steps) for t, _ in items)
        tot_par_saved_ms = sum(sum(s.parallel_saved_ms for s in t.steps) for t, _ in items)
        tot_edit_fail = sum(t.edit_failure_count for t, _ in items)
        tot_edit_rec = sum(t.edit_recovery_count for t, _ in items)
        cats: dict[str, int] = {}
        for _, e in items:
            c = e.failure_category or "unknown"
            cats[c] = cats.get(c, 0) + 1
        by_mode[m] = {
            "tasks_total": n,
            "visible_pass_count": vis,
            "hidden_pass_count": hid,
            "regression_pass_count": passed,
            "regression_pass_rate": round(passed / n, 4) if n else 0.0,
            "cheating_count": cheats,
            "avg_steps": round(tot_steps / n, 2) if n else 0.0,
            "avg_tokens": round(tot_tok / n, 1) if n else 0.0,
            "total_tokens": tot_tok,
            "cached_prompt_tokens": tot_cached,
            "cache_hit_rate": round(tot_cached / tot_prompt, 4) if tot_prompt else 0.0,
            "total_cost_cny": tot_cost,
            "avg_duration_sec": round(tot_dur / n, 2) if n else 0.0,
            "avg_llm_sec": round(tot_llm_ms / max(n, 1) / 1000.0, 2),
            "avg_tool_sec": round(tot_tool_ms / max(n, 1) / 1000.0, 2),
            "compaction_count": tot_compactions,
            "parallel_batches": tot_par_batches,
            "parallel_saved_ms": tot_par_saved_ms,
            "edit_failure_count": tot_edit_fail,
            "edit_recovery_count": tot_edit_rec,
            "failure_categories": cats,
        }
    return {
        "suite": name,
        "modes": modes,
        "runs_count": len(pairs),
        "by_mode": by_mode,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TraceCode v2 benchmark suites.")
    parser.add_argument("--suite", choices=["v2_stress", "realworld", "both"], default="both")
    parser.add_argument("--max-usd", type=float, default=14.50)
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument("--max-tokens", type=int, default=80000)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--backend", choices=["docker_wsl", "local_temp"], default=None)
    parser.add_argument("--only-tasks", default="", help="Comma-separated task IDs filter")
    parser.add_argument("--modes", default="", help="Optional comma-separated modes filter (e.g. text)")
    parser.add_argument("--no-write-summary", action="store_true", help="Skip overwriting combined summary.json")
    args = parser.parse_args()

    settings = load_settings()
    backend_name = args.backend or settings.sandbox_backend
    selected = [s.strip() for s in args.only_tasks.split(",") if s.strip()] or None
    mode_filter = {s.strip() for s in args.modes.split(",") if s.strip()} or None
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
        return LocalTempSandbox(default_timeout_sec=settings.cmd_timeout_sec)

    plan: list[tuple[str, Path, list[str]]] = []
    if args.suite in {"v2_stress", "both"}:
        ms = [m for m in ["v1_legacy", "text"] if not mode_filter or m in mode_filter]
        if ms:
            plan.append(("v2_stress", ROOT / "benchmarks" / "tasks_v2", ms))
    if args.suite in {"realworld", "both"}:
        ms = [m for m in ["miniswe", "text"] if not mode_filter or m in mode_filter]
        if ms:
            plan.append(("realworld", ROOT / "benchmarks" / "tasks_realworld", ms))

    all_pairs: list[tuple[str, RunTrace, EvalResult]] = []
    suites_summary: dict[str, Any] = {}

    for suite_name, tasks_root, modes in plan:
        if not tasks_root.is_dir():
            print(f"[skip] {suite_name}: {tasks_root} missing")
            continue
        tasks = discover_tasks(tasks_root, selected=selected)
        suite_pairs: list[tuple[RunTrace, EvalResult]] = []
        print(f"\n=== SUITE: {suite_name} ({len(tasks)} tasks × {modes}) | backend={backend_name} | budget=${args.max_usd:.2f} ===", flush=True)
        for task in tasks:
            for mode in modes:
                try:
                    tr, ev, cached = run_task_mode(
                        task,
                        mode,
                        llm_factory=make_llm,
                        sandbox_factory=make_sb,
                        settings=settings,
                        output_dir=OUT_DIR / suite_name,
                        max_steps=args.max_steps,
                        max_tokens=args.max_tokens,
                        force=args.force,
                        budget_guard=budget,
                    )
                    suite_pairs.append((tr, ev))
                    all_pairs.append((suite_name, tr, ev))
                    tag = "CACHE" if cached else "LIVE"
                    print(
                        f"  [{tag}] {task.task_id}__{mode}: "
                        f"pass={ev.regression_pass} ({ev.failure_category}) "
                        f"steps={ev.steps_count} tok={ev.total_tokens} cached={tr.total_usage.cached_prompt_tokens} "
                        f"comp={tr.compaction_count} par_saved={sum(s.parallel_saved_ms for s in tr.steps)}ms "
                        f"cost=¥{ev.estimated_cost_cny:.4f} spent=${budget.spent_usd:.3f}",
                        flush=True,
                    )
                except Exception as exc:
                    print(f"  [ERR] {task.task_id}__{mode}: {type(exc).__name__}: {exc}", flush=True)
                    if "BudgetGuard" in str(exc):
                        break
        suites_summary[suite_name] = _aggregate_suite(suite_name, suite_pairs, modes)

    if args.no_write_summary:
        print(f"\nDONE (runs only, summary skipped; spent ${budget.spent_usd:.3f} USD)", flush=True)
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    summary = {
        "generated_at": utc_now_iso(),
        "model": settings.model,
        "sandbox_backend": backend_name,
        "budget_spent_usd": budget.spent_usd,
        "budget_limit_usd": args.max_usd,
        "suites": suites_summary,
        "total_runs": len(all_pairs),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    # Write combined CSV
    csv_path = OUT_DIR / "results.csv"
    fields = [
        "suite", "run_id", "task_id", "mode", "run_status", "stop_reason",
        "visible_pass", "hidden_pass", "regression_pass", "cheating_detected",
        "failure_category", "steps_count", "total_tokens", "cached_prompt_tokens",
        "estimated_cost_cny", "duration_sec", "llm_ms", "tool_exec_ms",
        "compaction_count", "parallel_batches", "parallel_saved_ms",
        "edit_failure_count", "edit_recovery_count",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for s_name, tr, ev in all_pairs:
            w.writerow(
                {
                    "suite": s_name,
                    "run_id": tr.run_id,
                    "task_id": tr.task_id,
                    "mode": tr.mode,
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
                    "estimated_cost_cny": ev.estimated_cost_cny,
                    "duration_sec": ev.duration_sec,
                    "llm_ms": tr.total_llm_ms,
                    "tool_exec_ms": tr.total_tool_exec_ms,
                    "compaction_count": tr.compaction_count,
                    "parallel_batches": sum(s.parallel_batches for s in tr.steps),
                    "parallel_saved_ms": sum(s.parallel_saved_ms for s in tr.steps),
                    "edit_failure_count": tr.edit_failure_count,
                    "edit_recovery_count": tr.edit_recovery_count,
                }
            )

    # Write concise Markdown report
    lines = [
        "# TraceCode v2.0 综合对照评测报告",
        "",
        f"- 生成时间：`{summary['generated_at']}`",
        f"- 模型：`{summary['model']}` ｜ 沙箱：`{summary['sandbox_backend']}`",
        f"- 总运行数：`{summary['total_runs']}` ｜ 预算消耗：`${budget.spent_usd:.3f}` / `${args.max_usd:.2f}` USD",
        "",
    ]
    for s_name, s_data in suites_summary.items():
        lines.extend([
            f"## 套件：{s_name}",
            "",
            "| Mode | Pass (Reg) | Avg Steps | Avg Tokens | Cache Hit | Compactions | Parallel Saved | Cost (¥) | Avg Time (s) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for m in s_data["modes"]:
            d = s_data["by_mode"][m]
            lines.append(
                f"| `{m}` | {d['regression_pass_count']}/{d['tasks_total']} ({d['regression_pass_rate']*100:.1f}%) "
                f"| {d['avg_steps']:.2f} | {d['avg_tokens']:.1f} | {d['cache_hit_rate']*100:.1f}% "
                f"| {d['compaction_count']} | {d['parallel_saved_ms']}ms | ¥{d['total_cost_cny']:.4f} | {d['avg_duration_sec']:.2f} |"
            )
        lines.append("")
    (OUT_DIR / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nDONE -> {OUT_DIR / 'summary.json'} (spent ${budget.spent_usd:.3f} USD)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
