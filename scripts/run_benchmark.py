"""Run TraceCode 3-mode ablation benchmark (oneshot vs text vs ast)."""

from __future__ import annotations

import argparse
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.eval.benchmark import discover_tasks, run_task_mode, write_benchmark_artifacts
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import EvalResult, RunTrace, TokenUsage
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox
from tracecode.sandbox.local_temp import LocalTempSandbox


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TraceCode Slice 2 ablation benchmark.")
    parser.add_argument("--tasks-dir", default="benchmarks/tasks")
    parser.add_argument("--modes", nargs="+", choices=["oneshot", "text", "ast"], default=["oneshot", "text", "ast"])
    parser.add_argument("--tasks", nargs="*", default=None, help="Optional subset of task_ids")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--backend", choices=["docker_wsl", "local_temp"], default=None)
    parser.add_argument("--output-dir", default="data/benchmark_slice2")
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument("--max-tokens", type=int, default=80000)
    parser.add_argument("--force", action="store_true", help="Ignore cached runs and re-execute")
    parser.add_argument("--mock", action="store_true", help="Use offline mock LLM for smoke testing runner")
    args = parser.parse_args()

    settings = load_settings()
    backend_name = args.backend or settings.sandbox_backend
    settings = settings.model_copy(update={
        "sandbox_backend": backend_name,
        "model": "mock-bench" if args.mock else settings.model,
    })
    out_dir = Path(args.output_dir)
    tasks = discover_tasks(args.tasks_dir, selected=args.tasks)
    if not tasks:
        print("No matching tasks found.")
        return 1

    if not args.mock and (not settings.openai_api_key or settings.openai_api_key.startswith("sk-your-")):
        print("ERROR: Configure OPENAI_BASE_URL and OPENAI_API_KEY in .env first.")
        return 1

    def llm_factory():
        if args.mock:
            return MockLLMClient(
                responses=[
                    LLMResponse(
                        text="Mock no-op",
                        tool_calls=[],
                        usage=TokenUsage(prompt_tokens=100, completion_tokens=10, total_tokens=110),
                    )
                ],
                model_name="mock-bench",
            )
        return OpenAIRelayClient(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.model,
            api_mode=settings.api_mode,
            timeout_sec=120.0,
        )

    def sandbox_factory():
        if backend_name == "docker_wsl":
            return WSL2DockerSandbox(
                distro=settings.wsl_distro,
                image=settings.docker_image,
                default_timeout_sec=settings.cmd_timeout_sec,
            )
        return LocalTempSandbox(default_timeout_sec=settings.cmd_timeout_sec)

    jobs = [(task, mode) for task in tasks for mode in args.modes]
    total = len(jobs)
    print(
        f"TraceCode Benchmark: {len(tasks)} tasks x {len(args.modes)} modes = {total} runs | "
        f"backend={backend_name} | model={settings.model if not args.mock else 'mock-bench'} | workers={args.workers}"
    )

    lock = threading.Lock()
    done_cnt = 0
    results: list[EvalResult] = []
    traces: list[RunTrace] = []

    def _exec_job(task, mode):
        return run_task_mode(
            task,
            mode,
            llm_factory=llm_factory,
            sandbox_factory=sandbox_factory,
            settings=settings,
            output_dir=out_dir,
            max_steps=args.max_steps,
            max_tokens=args.max_tokens,
            force=args.force,
            sandbox_backend=backend_name,
        )

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(_exec_job, t, m): (t.task_id, m) for t, m in jobs}
        for fut in as_completed(futs):
            tid, mode = futs[fut]
            tr, ev, cached = fut.result()
            with lock:
                done_cnt += 1
                traces.append(tr)
                results.append(ev)
                tag = "CACHE" if cached else "RUN  "
                print(
                    f"[{done_cnt:>2}/{total}] {tag} {tid} | {mode:<7} | "
                    f"reg={'T' if ev.regression_pass else 'F'} "
                    f"(vis={'T' if ev.visible_pass else 'F'}/hid={'T' if ev.hidden_pass else 'F'}) | "
                    f"cheat={'T' if ev.cheating_detected else 'F'} | "
                    f"steps={ev.steps_count:>2} | tok={ev.total_tokens:>6} | "
                    f"cost=CNY {ev.estimated_cost_cny:.4f} | t={ev.duration_sec:.1f}s | status={tr.status.value} stop={tr.stop_reason}",
                    flush=True,
                )

    summary = write_benchmark_artifacts(out_dir, results, traces, modes=args.modes)
    print(f"\nSaved artifacts to {out_dir}: summary.json, results.csv, report.md")
    for mode in summary["modes"]:
        m = summary["by_mode"][mode]
        print(
            f"  SUMMARY {mode:<7}: reg={m['regression_pass_count']}/{m['tasks_total']} "
            f"({m['regression_pass_rate']*100:.1f}%) | avg_steps={m['avg_steps']:.2f} | "
            f"avg_tok={m['avg_tokens']:.1f} | total_cost=CNY {m['total_cost_cny']:.4f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
