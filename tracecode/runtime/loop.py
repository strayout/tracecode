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

_TRUNCATED_FINISH_REASONS = {"length", "incomplete", "max_output_tokens"}


def _estimate_context_chars(messages: list[dict[str, Any]]) -> int:
    total = 0
    for m in messages:
        total += len(str(m.get("content") or ""))
        for tc in m.get("tool_calls") or []:
            total += len(str(tc))
    return total


def _compact_old_tool_messages(messages: list[dict[str, Any]], keep_recent: int = 4) -> bool:
    """Trim verbose older tool observations while preserving system/user prompts and recent turns."""
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent:
        return False
    compacted = False
    target_indices = tool_indices[:-keep_recent] if keep_recent > 0 else tool_indices
    for idx in target_indices:
        content = str(messages[idx].get("content") or "")
        if len(content) > 200 and "[compacted]" not in content:
            first_line = content.splitlines()[0][:120]
            messages[idx]["content"] = f"[compacted] {first_line} ... (orig {len(content)} chars)"
            compacted = True
    return compacted


def _call_fingerprint(call: ToolCall) -> str:
    payload = json.dumps({"name": call.name, "args": call.arguments}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _batch_fingerprint(calls: list[ToolCall], results: list[ToolResult]) -> str:
    items = [
        {
            "name": c.name,
            "args": c.arguments,
            "ok": r.ok,
            "out": hashlib.sha256((r.output or r.error or "").encode("utf-8")).hexdigest()[:12],
        }
        for c, r in zip(calls, results)
    ]
    payload = json.dumps(items, sort_keys=True, ensure_ascii=False)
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
            try:
                cb({"type": event_type, "ts": utc_now_iso(), **data})
            except Exception:
                # Never let a broken event listener abort or mask the agent run outcome.
                pass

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
        last_batch_fp: str | None = None
        consecutive_batch_repeats = 0
        self._emit(event_callback, "run_started", {"run_id": rid, "task_id": task.task_id, "mode": mode})

        try:
            for step_idx in range(1, self.max_steps + 1):
                t0 = time.monotonic()
                guardrail_event: str | None = None

                # 1. Context budget check & progressive compaction before sending to LLM.
                if _estimate_context_chars(messages) > self.context_char_budget:
                    if _compact_old_tool_messages(messages, keep_recent=4):
                        guardrail_event = "context_compacted"
                    if _estimate_context_chars(messages) > self.context_char_budget:
                        if _compact_old_tool_messages(messages, keep_recent=1):
                            guardrail_event = "context_compacted"
                    if _estimate_context_chars(messages) > self.context_char_budget:
                        trace.status = RunStatus.FAILED
                        trace.stop_reason = "context_budget_exceeded"
                        trace.error = (
                            f"Context size ({_estimate_context_chars(messages)} chars) exceeds "
                            f"budget ({self.context_char_budget} chars) even after compaction."
                        )
                        break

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
                # Register step BEFORE executing tools so mid-turn exceptions preserve partial records.
                trace.steps.append(step)

                # 3. Token budget check BEFORE accepting final answer or executing any tool!
                if trace.total_usage.total_tokens >= self.max_tokens:
                    step.guardrail_event = "token_budget_exceeded"
                    step.elapsed_ms = int((time.monotonic() - t0) * 1000)
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = "token_budget_exceeded"
                    break

                # 4. Exit check when model emits no tool calls.
                if not llm_resp.tool_calls:
                    step.elapsed_ms = int((time.monotonic() - t0) * 1000)
                    trace.final_summary = llm_resp.text
                    finish = (llm_resp.raw_finish_reason or "").lower()
                    if finish in _TRUNCATED_FINISH_REASONS:
                        trace.status = RunStatus.FAILED
                        trace.stop_reason = f"model_{finish}"
                    else:
                        trace.status = RunStatus.COMPLETED
                        trace.stop_reason = "model_finished"
                    self._emit(
                        event_callback,
                        "step_completed",
                        {
                            "run_id": rid,
                            "step_index": step_idx,
                            "final": True,
                            "status": trace.status.value,
                            "summary": llm_resp.text,
                        },
                    )
                    break

                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": llm_resp.text or None,
                    "tool_calls": _to_openai_tool_calls(llm_resp.tool_calls),
                }
                if llm_resp.raw_items:
                    assistant_msg["_responses_items"] = llm_resp.raw_items
                messages.append(assistant_msg)

                # 5. Execute tool calls with repeat-loop & HITL approval guardrails.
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
                        # Let approval_callback emit approval_requested strictly AFTER entering waiting state.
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

                # Also detect stalled repeating multi-call batches (e.g. A+B repeated 3 turns with same results).
                if not repeat_tripped and not aborted and len(step.tool_results) == len(llm_resp.tool_calls):
                    bfp = _batch_fingerprint(llm_resp.tool_calls, step.tool_results)
                    if bfp == last_batch_fp:
                        consecutive_batch_repeats += 1
                    else:
                        last_batch_fp = bfp
                        consecutive_batch_repeats = 1
                    if consecutive_batch_repeats >= 3:
                        step.guardrail_event = "repeat_loop_detected"
                        repeat_tripped = True

                step.elapsed_ms = int((time.monotonic() - t0) * 1000)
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

                if repeat_tripped:
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = "repeat_loop_detected"
                    break
                if aborted:
                    trace.status = RunStatus.ABORTED
                    trace.stop_reason = "approval_aborted"
                    break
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
                if not trace.stop_reason or trace.stop_reason == "model_finished":
                    trace.stop_reason = "diff_capture_failed"
                msg = f"diff_error: {type(diff_exc).__name__}: {diff_exc}"
                trace.error = f"{trace.error} | {msg}" if trace.error else msg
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
