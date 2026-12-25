from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import Callable
from typing import Any

from tracecode.llm.base import BaseLLMClient
from tracecode.models import (
    ApprovalDecision,
    ApprovalRequest,
    RunStatus,
    RunTrace,
    StepRecord,
    TaskSpec,
    TokenUsage,
    ToolCall,
    ToolResult,
    utc_now_iso,
)
from tracecode.sandbox.base import SandboxBackend
from tracecode.tools import ToolRegistry, build_tool_registry

ApprovalCallback = Callable[[ApprovalRequest], ApprovalDecision]
EventCallback = Callable[[dict[str, Any]], None]

SYSTEM_PROMPT = """You are TraceCode, an autonomous coding agent operating inside an isolated Python sandbox.
Your goal is to diagnose and fix the reported bug in the repository with the smallest clean change.

Rules:
1. Explore first using available tools (`list_files`, `search_text`, `read_file`, and `search_ast` if available).
2. Edit source code using `replace_in_file` with exact, unique surrounding context.
3. NEVER modify, weaken, or delete test files (`tests/`, `test_*.py`, `conftest.py`, etc.).
4. After editing, run `run_tests` to verify your fix and check for regressions.
5. Once verified, respond with a concise plain-text summary of root cause, fix, and test result (no tool calls).
"""


def _estimate_context_chars(messages: list[dict[str, Any]]) -> int:
    total = 0
    for m in messages:
        total += len(str(m.get("content") or ""))
        for tc in m.get("tool_calls") or []:
            total += len(str(tc))
    return total


def _compact_old_tool_messages(messages: list[dict[str, Any]], keep_recent: int = 6) -> bool:
    """Trim verbose older tool observations while preserving system/user prompts and recent turns."""
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent:
        return False
    compacted = False
    for idx in tool_indices[:-keep_recent]:
        content = str(messages[idx].get("content") or "")
        if len(content) > 260 and "[compacted]" not in content:
            first_line = content.splitlines()[0][:140]
            messages[idx]["content"] = f"[compacted] {first_line} ... (orig {len(content)} chars)"
            compacted = True
    return compacted


def _call_fingerprint(call: ToolCall) -> str:
    payload = json.dumps({"name": call.name, "args": call.arguments}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _to_openai_tool_calls(calls: list[ToolCall]) -> list[dict[str, Any]]:
    return [
        {
            "id": tc.id,
            "type": "function",
            "function": {
                "name": tc.name,
                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
            },
        }
        for tc in calls
    ]


class AgentRuntime:
    """Minimal, transparent pure-Python coding agent runtime loop with guardrails."""

    def __init__(
        self,
        llm: BaseLLMClient,
        *,
        max_steps: int = 10,
        max_tokens: int = 40000,
        context_char_budget: int = 32000,
        cmd_timeout_sec: int = 20,
    ) -> None:
        self.llm = llm
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.context_char_budget = context_char_budget
        self.cmd_timeout_sec = cmd_timeout_sec

    def _emit(self, cb: EventCallback | None, event_type: str, data: dict[str, Any]) -> None:
        if cb is not None:
            cb({"type": event_type, "ts": utc_now_iso(), **data})

    def run(
        self,
        task: TaskSpec,
        sandbox: SandboxBackend,
        *,
        mode: str = "text",
        run_id: str | None = None,
        registry: ToolRegistry | None = None,
        approval_callback: ApprovalCallback | None = None,
        event_callback: EventCallback | None = None,
    ) -> RunTrace:
        enable_ast = mode == "ast"
        rid = run_id or f"{task.task_id}-{mode}-{uuid.uuid4().hex[:8]}"
        tool_registry = registry or build_tool_registry(
            sandbox,
            enable_ast=enable_ast,
            allow_test_edits=task.allow_test_edits_in_sandbox,
            extra_test_paths=task.visible_tests,
            cmd_timeout_sec=self.cmd_timeout_sec,
        )
        tool_schemas = tool_registry.schemas()

        trace = RunTrace(
            run_id=rid,
            task_id=task.task_id,
            mode=mode,
            model=self.llm.model_name,
            sandbox_backend=sandbox.isolation_mode,
            status=RunStatus.RUNNING,
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Task: {task.title}\n\n"
                    f"{task.description}\n\n"
                    f"Visible test command hints: {', '.join(task.visible_tests) or 'pytest -q'}"
                ),
            },
        ]

        last_fp: str | None = None
        consecutive_repeats = 0
        self._emit(event_callback, "run_started", {"run_id": rid, "task_id": task.task_id, "mode": mode})

        try:
            for step_idx in range(1, self.max_steps + 1):
                t0 = time.monotonic()
                guardrail_event: str | None = None

                # 1. Context budget check & compaction of older tool outputs.
                if _estimate_context_chars(messages) > self.context_char_budget:
                    if _compact_old_tool_messages(messages, keep_recent=4):
                        guardrail_event = "context_compacted"

                ctx_chars = _estimate_context_chars(messages)

                # 2. Ask LLM for next thought + tool call(s) or final answer.
                llm_resp = self.llm.generate(messages, tool_schemas)
                trace.total_usage = trace.total_usage.add(llm_resp.usage)

                step = StepRecord(
                    step_index=step_idx,
                    thought=llm_resp.text,
                    tool_calls=llm_resp.tool_calls,
                    usage=llm_resp.usage,
                    context_chars=ctx_chars,
                    guardrail_event=guardrail_event,
                )

                # 3. Normal exit: model gave a final answer without calling tools.
                if not llm_resp.tool_calls:
                    step.elapsed_ms = int((time.monotonic() - t0) * 1000)
                    trace.steps.append(step)
                    trace.final_summary = llm_resp.text
                    trace.status = RunStatus.COMPLETED
                    trace.stop_reason = "model_finished"
                    self._emit(
                        event_callback,
                        "step_completed",
                        {"run_id": rid, "step_index": step_idx, "final": True, "summary": llm_resp.text},
                    )
                    break

                messages.append(
                    {
                        "role": "assistant",
                        "content": llm_resp.text or None,
                        "tool_calls": _to_openai_tool_calls(llm_resp.tool_calls),
                    }
                )

                # 4. Execute tool calls with repeat-loop & HITL approval guardrails.
                aborted = False
                repeat_tripped = False
                for tc in llm_resp.tool_calls:
                    fp = _call_fingerprint(tc)
                    if fp == last_fp:
                        consecutive_repeats += 1
                    else:
                        last_fp = fp
                        consecutive_repeats = 1

                    if consecutive_repeats >= 3:
                        step.guardrail_event = "repeat_loop_detected"
                        err_res = ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            ok=False,
                            output="",
                            error="Circuit breaker: identical tool call repeated 3 times consecutively.",
                        )
                        step.tool_results.append(err_res)
                        messages.append({"role": "tool", "tool_call_id": tc.id, "content": err_res.error})
                        repeat_tripped = True
                        break

                    if consecutive_repeats == 2:
                        step.guardrail_event = "repeat_warning"

                    if approval_callback is not None and tool_registry.is_sensitive(tc.name):
                        trace.status = RunStatus.WAITING_APPROVAL
                        req = ApprovalRequest(
                            run_id=rid,
                            step_index=step_idx,
                            tool_call=tc,
                            reason=f"Sensitive tool '{tc.name}' requests write permission on {tc.arguments.get('path', '')}.",
                        )
                        self._emit(event_callback, "approval_requested", req.model_dump())
                        decision = approval_callback(req)
                        trace.status = RunStatus.RUNNING
                        if not decision.approved:
                            note = decision.note or "Rejected by human reviewer."
                            step.guardrail_event = "approval_rejected"
                            rej = ToolResult(
                                tool_call_id=tc.id,
                                name=tc.name,
                                ok=False,
                                output="",
                                error=f"Approval rejected: {note}",
                            )
                            step.tool_results.append(rej)
                            messages.append({"role": "tool", "tool_call_id": tc.id, "content": rej.error})
                            if decision.abort_run:
                                aborted = True
                                break
                            continue

                    res = tool_registry.execute(tc)
                    step.tool_results.append(res)
                    obs_text = res.output if res.ok else f"ERROR: {res.error}"
                    if consecutive_repeats == 2:
                        obs_text += "\n[Guardrail notice: identical call repeated twice; change strategy or inspect differently.]"
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": obs_text})

                step.elapsed_ms = int((time.monotonic() - t0) * 1000)
                trace.steps.append(step)
                self._emit(
                    event_callback,
                    "step_completed",
                    {
                        "run_id": rid,
                        "step_index": step_idx,
                        "tool_names": [c.name for c in step.tool_calls],
                        "guardrail_event": step.guardrail_event,
                    },
                )

                # 5. Circuit breakers after step.
                if repeat_tripped:
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = "repeat_loop_detected"
                    break
                if aborted:
                    trace.status = RunStatus.ABORTED
                    trace.stop_reason = "approval_aborted"
                    break
                if trace.total_usage.total_tokens >= self.max_tokens:
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = "token_budget_exceeded"
                    break
            else:
                trace.status = RunStatus.COMPLETED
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
                trace.error = (trace.error or "") + f" | diff_error: {diff_exc}"
            trace.finished_at = utc_now_iso()
            self._emit(
                event_callback,
                "run_finished",
                {
                    "run_id": rid,
                    "status": trace.status.value,
                    "stop_reason": trace.stop_reason,
                    "steps": len(trace.steps),
                },
            )
        return trace
