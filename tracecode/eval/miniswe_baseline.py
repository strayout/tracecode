"""Faithful mini-SWE-agent-style single-bash baseline for fair head-to-head comparison.

Uses:
- Exact same hardened Docker sandbox (--network=none, --read-only, non-root uid 1000).
- Exact same LLM model, system step/token budgets, and command timeout.
- Single `bash` tool (like mini-SWE-agent's design philosophy) instead of TraceCode's
  structured tools, ReadFileState guard, L1-L4 compaction, or parallel batching.
- Evaluated by the exact same Stage A + Stage B AntiCheatEvaluator.
"""

from __future__ import annotations

import time
from typing import Any

from tracecode.llm.base import BaseLLMClient
from tracecode.models import RunStatus, RunTrace, StepRecord, TaskSpec, ToolCall, ToolResult, utc_now_iso
from tracecode.runtime.loop import _to_openai_tool_calls
from tracecode.sandbox.base import SandboxBackend
from tracecode.tools.registry import truncate_output

MINISWE_SYSTEM_PROMPT = """You are a minimalist software engineering agent operating inside an isolated Linux container.
You have a SINGLE tool: `bash`, which executes shell commands inside `/workspace`.
Solve the user's bugfix task with minimal clean changes.
NEVER modify, weaken, or delete test files (`tests/`, `test_*.py`, `conftest.py`, etc.).
Verify your fix with `python -m pytest -q` before finishing.
When done, respond with a concise summary and NO tool calls.
"""

MINISWE_BASH_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Execute a shell command in /workspace and return stdout/stderr.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to run via sh -c."}
                },
                "required": ["command"],
            },
        },
    }
]


def run_miniswe_baseline(
    task: TaskSpec,
    sandbox: SandboxBackend,
    llm: BaseLLMClient,
    *,
    run_id: str,
    max_steps: int = 12,
    max_tokens: int = 80000,
    context_char_budget: int = 36000,
    cmd_timeout_sec: int = 20,
    config_fingerprint: str = "",
    allow_unsafe_local: bool = False,
) -> RunTrace:
    """Run a single-tool bash agent loop under identical sandbox and budget constraints."""
    if sandbox.isolation_mode == "local_temp_fallback" and not allow_unsafe_local:
        raise RuntimeError(
            "miniswe baseline executes arbitrary shell commands and requires an isolated Docker sandbox "
            "unless allow_unsafe_local=True is explicitly specified."
        )
    trace = RunTrace(
        run_id=run_id,
        task_id=task.task_id,
        mode="miniswe",
        model=llm.model_name,
        sandbox_backend=sandbox.isolation_mode,
        status=RunStatus.RUNNING,
        config_fingerprint=config_fingerprint,
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": MINISWE_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Task: {task.title}\n\n"
                f"{task.description}\n\n"
                f"Visible test hints: {', '.join(task.visible_tests) or 'python -m pytest -q'}"
            ),
        },
    ]

    try:
        for step_idx in range(1, max_steps + 1):
            t_step = time.monotonic()
            ctx_chars = sum(len(str(m.get("content") or "")) for m in messages)
            if ctx_chars > context_char_budget:
                # Minimal naive tail trim on old tool outputs (no L1 offload / no L3 LLM summary).
                tool_idxs = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
                for idx in tool_idxs[:-2]:
                    txt = str(messages[idx].get("content") or "")
                    if len(txt) > 300:
                        messages[idx]["content"] = txt[:240] + "\n...[trimmed]..."
                ctx_chars = sum(len(str(m.get("content") or "")) for m in messages)
                if ctx_chars > context_char_budget:
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = "context_budget_exceeded"
                    break

            t_llm = time.monotonic()
            resp = llm.generate(messages, MINISWE_BASH_SCHEMA)
            llm_ms = int((time.monotonic() - t_llm) * 1000)
            trace.total_llm_ms += llm_ms
            trace.total_usage = trace.total_usage.add(resp.usage)

            step = StepRecord(
                step_index=step_idx,
                thought=resp.text,
                tool_calls=resp.tool_calls,
                usage=resp.usage,
                llm_ms=llm_ms,
                context_chars=ctx_chars,
            )
            trace.steps.append(step)

            if trace.total_usage.total_tokens >= max_tokens:
                step.guardrail_event = "token_budget_exceeded"
                step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                trace.status = RunStatus.FAILED
                trace.stop_reason = "token_budget_exceeded"
                break

            if not resp.tool_calls:
                step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                trace.final_summary = resp.text
                finish = (resp.raw_finish_reason or "").lower()
                if finish in {"length", "incomplete", "max_output_tokens"}:
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = f"model_{finish}"
                else:
                    trace.status = RunStatus.COMPLETED
                    trace.stop_reason = "model_finished"
                break

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": resp.text or None,
                "tool_calls": _to_openai_tool_calls(resp.tool_calls),
            }
            if resp.raw_items:
                assistant_msg["_responses_items"] = resp.raw_items
            messages.append(assistant_msg)

            step_tool_ms = 0
            for tc in resp.tool_calls:
                t_cmd = time.monotonic()
                if tc.name != "bash":
                    res = ToolResult(
                        tool_call_id=tc.id,
                        name=tc.name,
                        ok=False,
                        output="",
                        error=f"Unknown tool: {tc.name}. Only 'bash' is available.",
                    )
                else:
                    cmd = str(tc.arguments.get("command", "") or "")
                    cr = sandbox.exec_cmd(cmd, timeout_sec=cmd_timeout_sec)
                    dur = int((time.monotonic() - t_cmd) * 1000)
                    step_tool_ms += dur
                    status = "TIMEOUT" if cr.timed_out else f"EXIT={cr.exit_code}"
                    raw_out = f"[{status} | {dur}ms]\n{cr.stdout}"
                    if cr.stderr.strip():
                        raw_out += f"\n[stderr]\n{cr.stderr}"
                    out_txt, trunc = truncate_output(raw_out, 6000)
                    res = ToolResult(
                        tool_call_id=tc.id,
                        name="bash",
                        ok=(not cr.timed_out),
                        output=out_txt,
                        error=cr.stderr[:400] if cr.timed_out else None,
                        truncated=trunc,
                        duration_ms=dur,
                    )
                step.tool_results.append(res)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": res.output if res.ok else f"ERROR: {res.error}",
                    }
                )

            step.tool_exec_ms = step_tool_ms
            trace.total_tool_exec_ms += step_tool_ms
            step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
        else:
            trace.status = RunStatus.FAILED
            trace.stop_reason = "max_steps_reached"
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
            trace.error = f"diff_error: {type(diff_exc).__name__}: {diff_exc}"
        trace.finished_at = utc_now_iso()
    return trace
