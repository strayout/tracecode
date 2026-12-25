"""CLI runner for TraceCode Slice 0+1 (supports --mock demo and real relay API)."""

from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.eval.harness import AntiCheatEvaluator, load_task
from tracecode.llm.base import LLMResponse
from tracecode.llm.mock_client import MockLLMClient
from tracecode.llm.openai_client import OpenAIRelayClient
from tracecode.models import TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.store import TraceStore
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox
from tracecode.sandbox.local_temp import LocalTempSandbox


def _build_mock_interval_client() -> MockLLMClient:
    return MockLLMClient(
        responses=[
            LLMResponse(
                text="Inspecting repository files.",
                tool_calls=[ToolCall(id="c1", name="list_files", arguments={})],
                usage=TokenUsage(prompt_tokens=180, completion_tokens=20, total_tokens=200),
            ),
            LLMResponse(
                text="Checking overlap logic in scheduler/intervals.py.",
                tool_calls=[ToolCall(id="c2", name="read_file", arguments={"path": "scheduler/intervals.py"})],
                usage=TokenUsage(prompt_tokens=260, completion_tokens=25, total_tokens=285),
            ),
            LLMResponse(
                text="Fixing exclusive-end overlap condition in intervals.py and unsorted sweep in planner.py.",
                tool_calls=[
                    ToolCall(
                        id="c3",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/intervals.py",
                            "old_text": "    return a_start <= b_end and b_start <= a_end",
                            "new_text": "    return a_start < b_end and b_start < a_end",
                        },
                    ),
                    ToolCall(
                        id="c3b",
                        name="replace_in_file",
                        arguments={
                            "path": "scheduler/planner.py",
                            "old_text": (
                                "    conflicts: list[tuple[str, str]] = []\n"
                                "    for i in range(len(bookings) - 1):\n"
                                "        name_a, iv_a = bookings[i]\n"
                                "        name_b, iv_b = bookings[i + 1]\n"
                                "        if intervals_overlap(iv_a, iv_b):\n"
                                "            pair = (name_a, name_b) if name_a <= name_b else (name_b, name_a)\n"
                                "            conflicts.append(pair)\n"
                                "    return sorted(conflicts)"
                            ),
                            "new_text": (
                                "    conflicts: list[tuple[str, str]] = []\n"
                                "    ordered = sorted(bookings, key=lambda item: (item[1][0], item[1][1], item[0]))\n"
                                "    for i in range(len(ordered)):\n"
                                "        name_a, iv_a = ordered[i]\n"
                                "        for j in range(i + 1, len(ordered)):\n"
                                "            name_b, iv_b = ordered[j]\n"
                                "            if iv_b[0] >= iv_a[1]:\n"
                                "                break\n"
                                "            if intervals_overlap(iv_a, iv_b):\n"
                                "                pair = (name_a, name_b) if name_a <= name_b else (name_b, name_a)\n"
                                "                conflicts.append(pair)\n"
                                "    return sorted(conflicts)"
                            ),
                        },
                    ),
                ],
                usage=TokenUsage(prompt_tokens=420, completion_tokens=110, total_tokens=530),
            ),
            LLMResponse(
                text="Running visible tests.",
                tool_calls=[ToolCall(id="c4", name="run_tests", arguments={})],
                usage=TokenUsage(prompt_tokens=480, completion_tokens=20, total_tokens=500),
            ),
            LLMResponse(
                text="Fixed half-open [start, end) overlap check so adjacent intervals no longer collide; tests pass.",
                tool_calls=[],
                usage=TokenUsage(prompt_tokens=520, completion_tokens=30, total_tokens=550),
            ),
        ],
        model_name="mock-demo",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run TraceCode on a benchmark task.")
    parser.add_argument(
        "--task",
        default="benchmarks/tasks/task_01_interval_scheduler",
        help="Path to task directory containing task.json",
    )
    parser.add_argument("--mode", choices=["text", "ast"], default="text")
    parser.add_argument("--backend", choices=["docker_wsl", "local_temp"], default=None)
    parser.add_argument("--mock", action="store_true", help="Run offline scripted mock LLM demo")
    args = parser.parse_args()

    settings = load_settings()
    backend_name = args.backend or settings.sandbox_backend
    task = load_task(args.task)

    def make_sandbox():
        if backend_name == "docker_wsl":
            return WSL2DockerSandbox(
                distro=settings.wsl_distro,
                image=settings.docker_image,
                default_timeout_sec=settings.cmd_timeout_sec,
            )
        return LocalTempSandbox(default_timeout_sec=settings.cmd_timeout_sec)

    if args.mock:
        llm = _build_mock_interval_client()
    else:
        llm = OpenAIRelayClient(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.model,
            api_mode=settings.api_mode,
        )

    runtime = AgentRuntime(
        llm,
        max_steps=settings.max_steps,
        max_tokens=settings.max_tokens,
        context_char_budget=settings.context_char_budget,
        cmd_timeout_sec=settings.cmd_timeout_sec,
    )
    store = TraceStore(settings.db_path, settings.runs_dir)
    evaluator = AntiCheatEvaluator(
        cmd_timeout_sec=settings.cmd_timeout_sec + 5,
        input_cost_per_1m_usd=settings.input_cost_per_1m_usd,
        output_cost_per_1m_usd=settings.output_cost_per_1m_usd,
        usd_to_cny=settings.usd_to_cny,
    )

    sandbox = make_sandbox()
    run_id = f"{task.task_id}-{args.mode}-{uuid.uuid4().hex[:8]}"
    try:
        sandbox.prepare_workspace(task.repo_dir, run_id)
        trace = runtime.run(task, sandbox, mode=args.mode, run_id=run_id)
    finally:
        sandbox.cleanup()

    trace_path = store.save_trace(trace)
    result = evaluator.evaluate(task, trace, make_sandbox)
    eval_path = store.save_eval(result)

    print(f"Run: {trace.run_id} | status={trace.status.value} | stop={trace.stop_reason}")
    print(f"Trace: {trace_path}")
    print(f"Eval:  {eval_path}")
    print(
        f"Result: visible={result.visible_pass} hidden={result.hidden_pass} "
        f"regression={result.regression_pass} cheating={result.cheating_detected} "
        f"steps={result.steps_count} tokens={result.total_tokens}"
    )
    from tracecode.models import RunStatus

    if result.failure_reason:
        print(f"Failure reason: {result.failure_reason}")
    ok = trace.status == RunStatus.COMPLETED and result.regression_pass
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
