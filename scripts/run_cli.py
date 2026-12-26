"""Unified CLI runner for TraceCode v2 (benchmark tasks OR real local projects)."""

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
from tracecode.mcp import McpManager
from tracecode.models import RunStatus, TokenUsage, ToolCall
from tracecode.runtime.loop import AgentRuntime
from tracecode.runtime.workspace import WorkspaceService, build_local_project_task
from tracecode.sandbox.docker_local import LocalDockerSandbox
from tracecode.sandbox.docker_wsl import WSL2DockerSandbox
from tracecode.sandbox.local_temp import LocalTempSandbox
from tracecode.storage import create_repository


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
                        name="read_file",
                        arguments={"path": "scheduler/planner.py"},
                    ),
                ],
                usage=TokenUsage(prompt_tokens=420, completion_tokens=110, total_tokens=530),
            ),
            LLMResponse(
                text="Updating planner.py.",
                tool_calls=[
                    ToolCall(
                        id="c3c",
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
                    )
                ],
                usage=TokenUsage(prompt_tokens=450, completion_tokens=120, total_tokens=570),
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
    parser = argparse.ArgumentParser(description="Run TraceCode v2 on a benchmark task or local project.")
    parser.add_argument("--task", default="benchmarks/tasks/task_01_interval_scheduler")
    parser.add_argument("--project", default=None, help="Local project directory for real-project mode")
    parser.add_argument("--prompt", default=None, help="Natural language task prompt (with --project)")
    parser.add_argument("--test-cmd", default="pytest -q", help="Test file/hint for local project")
    parser.add_argument("--mode", choices=["text", "ast"], default="text")
    parser.add_argument("--permission-mode", choices=["default", "accept_edits", "plan_readonly"], default="accept_edits")
    parser.add_argument("--backend", choices=["docker_wsl", "docker_local", "local_temp"], default=None)
    parser.add_argument("--mock", action="store_true", help="Run offline scripted mock LLM demo")
    parser.add_argument("--enable-mcp", action="store_true", help="Connect stdio MCP servers from tracecode_mcp.json")
    parser.add_argument("--apply", action="store_true", help="Apply resulting patch to --project after passing")
    args = parser.parse_args()

    settings = load_settings()
    backend_name = args.backend or settings.sandbox_backend
    store = create_repository(settings)
    ws_svc = WorkspaceService(store, settings)

    if args.project:
        if not args.prompt:
            raise SystemExit("--prompt is required when using --project")
        proj = ws_svc.register_project(args.project, default_test_cmd=args.test_cmd)
        task = build_local_project_task(proj, args.prompt, test_cmd=args.test_cmd)
        workspace_type = "local_project"
        source_repo_dir = str(Path(args.project).resolve())
    else:
        task = load_task(args.task)
        workspace_type = "benchmark"
        source_repo_dir = None

    def make_sandbox():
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

    llm = (
        _build_mock_interval_client()
        if args.mock
        else OpenAIRelayClient(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.model,
            api_mode=settings.api_mode,
        )
    )

    mcp_mgr = McpManager() if args.enable_mcp else None
    extra_tools = None
    if mcp_mgr is not None:
        mcp_mgr.connect_from_config()
        extra_tools = mcp_mgr.get_tool_defs()

    runtime = AgentRuntime(
        llm,
        max_steps=settings.max_steps,
        max_tokens=settings.max_tokens,
        context_char_budget=settings.context_char_budget,
        cmd_timeout_sec=settings.cmd_timeout_sec,
        permission_mode=args.permission_mode,
        artifacts_dir=settings.artifacts_dir,
        transcripts_dir=settings.transcripts_dir,
        mcp_host_policy=mcp_mgr.host_policy if mcp_mgr else None,
    )

    sandbox = make_sandbox()
    run_id = f"cli-{uuid.uuid4().hex[:10]}"
    try:
        sandbox.prepare_workspace(task.repo_dir, run_id)
        trace = runtime.run(
            task,
            sandbox,
            mode=args.mode,
            run_id=run_id,
            extra_tools=extra_tools,
            workspace_type=workspace_type,
            source_repo_dir=source_repo_dir,
        )
    finally:
        sandbox.cleanup()
        if mcp_mgr is not None:
            mcp_mgr.close_all()

    trace_path = store.save_trace(trace)
    print(
        f"Run: {trace.run_id} | status={trace.status.value} | stop={trace.stop_reason} "
        f"| steps={len(trace.steps)} | tokens={trace.total_usage.total_tokens} "
        f"| cached={trace.total_usage.cached_prompt_tokens} | compactions={trace.compaction_count}"
    )
    print(f"Trace: {trace_path} | storage={store.backend_name}")

    if workspace_type == "benchmark":
        evaluator = AntiCheatEvaluator(
            cmd_timeout_sec=settings.cmd_timeout_sec + 5,
            input_cost_per_1m_usd=settings.input_cost_per_1m_usd,
            output_cost_per_1m_usd=settings.output_cost_per_1m_usd,
            usd_to_cny=settings.usd_to_cny,
        )
        result = evaluator.evaluate(task, trace, make_sandbox)
        eval_path = store.save_eval(result)
        print(f"Eval:  {eval_path}")
        print(
            f"Result: visible={result.visible_pass} hidden={result.hidden_pass} "
            f"regression={result.regression_pass} cheating={result.cheating_detected}"
        )
        return 0 if (trace.status == RunStatus.COMPLETED and result.regression_pass) else 1

    if args.apply and trace.status == RunStatus.COMPLETED and trace.patch_diff.strip():
        applied = ws_svc.apply_patch_to_project(trace.run_id)
        print(f"Applied to {applied['target_root']} (backup: {applied['backup_dir']})")
    return 0 if trace.status == RunStatus.COMPLETED else 1


if __name__ == "__main__":
    raise SystemExit(main())
