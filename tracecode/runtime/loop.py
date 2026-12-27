from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from tracecode.config import DEFAULT_MAX_STEPS, DEFAULT_MAX_TOKENS
from tracecode.llm.base import BaseLLMClient, is_prompt_too_long_error
from tracecode.models import (
    ApprovalDecision,
    ApprovalRequest,
    CompactionEvent,
    RunStatus,
    RunTrace,
    StepRecord,
    TaskSpec,
    ToolCall,
    ToolResult,
    utc_now_iso,
)
from tracecode.runtime.budget import (
    FINAL_OUTPUT_LIMIT,
    CallForecast,
    ended_with_tests,
    final_messages,
    grace_allowance,
    request_size,
    valid_final,
)
from tracecode.runtime.context import (
    ContextCompactor,
    ensure_tool_call_pairing,
    estimate_context_chars,
)
from tracecode.runtime.hooks import (
    HookManager,
    LoopGuardState,
    evaluate_goal_judge,
    make_stop_verification_hook,
)
from tracecode.runtime.permissions import PermissionEngine, PermissionMode
from tracecode.runtime.router import ComplexityRouter, EscalationTracker
from tracecode.runtime.subagent import make_explore_subagent_tool
from tracecode.sandbox.base import SandboxBackend
from tracecode.tools import ReadFileState, ToolDef, ToolRegistry, build_tool_registry
from tracecode.tools.ast_tools import make_ast_tools
from tracecode.tools.pytest_scope import PytestScopes

logger = logging.getLogger(__name__)

ApprovalCallback = Callable[[ApprovalRequest], ApprovalDecision]
EventCallback = Callable[[dict[str, Any]], None]
CheckpointCallback = Callable[[dict[str, Any]], None]

SYSTEM_PROMPT = """You are TraceCode, an autonomous coding agent operating inside an isolated Python sandbox.
Your goal is to diagnose and fix the reported issue in the repository with the smallest clean change.

Rules:
1. Explore first using available read-only tools (`list_files`, `search_text`, `read_file`, and `search_ast` if available). You may batch multiple independent read-only calls in the same turn.
2. ALWAYS call `read_file` on an existing file before editing it with `replace_in_file` or `write_file`.
3. Prefer `replace_in_file` with exact, unique surrounding context. Use `write_file` only for new files or full rewrites.
4. If a tool output is offloaded to `<persisted-output>`, use `read_artifact` to inspect targeted line ranges.
5. NEVER modify, weaken, or delete test files (`tests/`, `test_*.py`, `conftest.py`, etc.) or secret files (`.env*`).
6. After editing, run `run_tests` to verify your fix and check for regressions.
7. Once verified, respond with a concise plain-text summary of root cause, fix, and test result (no tool calls).
"""

_RUN_PYTHON_RULE_6_SUFFIX = (
    " Use `run_python` ONLY if `run_tests` already passes without reproducing the reported issue,"
    " or to isolate a subtle edge case after a failed edit."
)

_TRUNCATED_FINISH_REASONS = {"length", "incomplete", "max_output_tokens"}


def _compact_old_tool_messages_v1(messages: list[dict[str, Any]], keep_recent: int = 4) -> bool:
    """Legacy V1 compaction retained strictly for V1-vs-V2 ablation comparisons."""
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


def _default_artifact_roots() -> tuple[Path, Path]:
    root = Path(__file__).resolve().parent.parent.parent / "data"
    return root / "artifacts", root / "transcripts"


class AgentRuntime:
    """TraceCode v2 pure-Python coding agent runtime.

    Upgrades integrated from Claude Code architecture references:
    - 4-level progressive context compaction (L1 offload -> L2 micro -> L3 summary -> L4 reactive).
    - Read-before-edit & sha256 staleness guard + fuzzy quote/whitespace recovery hints.
    - Parallel read-only tool batching (ThreadPoolExecutor) with strict serial write barriers.
    - Decoupled Pre/Post/Stop Hooks & strict `deny > ask > allow` PermissionEngine.
    - Granular timing breakdown (llm_ms / tool_exec_ms / approval_wait_ms) & cached token tracking.
    - Strict tool_call/tool pairing on abort/breaker, checkpoint resume, and cancellation.
    """

    def __init__(
        self,
        llm: BaseLLMClient,
        *,
        max_steps: int = DEFAULT_MAX_STEPS,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        context_char_budget: int = 32000,
        cmd_timeout_sec: int = 20,
        permission_mode: PermissionMode = "default",
        enable_v2_features: bool = True,
        max_parallel_workers: int = 4,
        max_output_chars: int = 6000,
        artifacts_dir: Path | str | None = None,
        transcripts_dir: Path | str | None = None,
        verify_before_stop: bool = False,
        stream_deltas: bool = False,
        mcp_host_policy: dict[tuple[str, str], Any] | None = None,
        enable_explore_subagent: bool = False,
        goal_judge: bool = False,
        max_goal_judges: int = 2,
        enable_run_python: bool | None = None,
        enable_dynamic_escalation: bool = False,
        enable_reference_tools: bool = True,
        enable_grace_turn: bool = True,
    ) -> None:
        self.llm = llm
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.context_char_budget = context_char_budget
        self.cmd_timeout_sec = cmd_timeout_sec
        self.permission_mode = permission_mode
        self.enable_v2_features = enable_v2_features
        self.max_parallel_workers = max(1, max_parallel_workers)
        self.max_output_chars = max_output_chars
        self.verify_before_stop = verify_before_stop
        self.stream_deltas = stream_deltas
        self.mcp_host_policy = mcp_host_policy
        self.enable_explore_subagent = enable_explore_subagent
        self.goal_judge = goal_judge
        self.max_goal_judges = max(0, int(max_goal_judges))
        self.enable_run_python = enable_run_python
        self.enable_dynamic_escalation = enable_dynamic_escalation
        self.enable_reference_tools = enable_reference_tools
        self.enable_grace_turn = enable_grace_turn

        default_art, default_tr = _default_artifact_roots()
        self.compactor = ContextCompactor(
            artifacts_dir=Path(artifacts_dir) if artifacts_dir else default_art,
            transcripts_dir=Path(transcripts_dir) if transcripts_dir else default_tr,
            large_result_threshold=max_output_chars,
        )

    def _emit(self, cb: EventCallback | None, event_type: str, data: dict[str, Any]) -> None:
        if cb is not None:
            try:
                cb({"type": event_type, "ts": utc_now_iso(), **data})
            except Exception:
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
        checkpoint_callback: CheckpointCallback | None = None,
        cancel_event: threading.Event | None = None,
        initial_messages: list[dict[str, Any]] | None = None,
        initial_step_index: int = 0,
        initial_read_state: dict[str, dict[str, Any]] | None = None,
        initial_escalation: dict[str, Any] | None = None,
        extra_tools: list[ToolDef] | None = None,
        system_prompt_override: str | None = None,
        workspace_type: str = "benchmark",
        source_repo_dir: str | None = None,
        session_id: str | None = None,
        parent_run_id: str | None = None,
        config_fingerprint: str = "",
        selected_mode_reason: str = "",
    ) -> RunTrace:
        dynamic_active = bool(self.enable_dynamic_escalation or mode == "dynamic")
        initial_tier = mode
        if mode == "dynamic":
            if source_repo_dir:
                initial_tier, auto_reason = ComplexityRouter.select_dynamic_initial_mode(
                    source_repo_dir, task.description, allow_oneshot=False
                )
            elif task.repo_dir and Path(task.repo_dir).is_dir():
                initial_tier, auto_reason = ComplexityRouter.select_dynamic_initial_mode(
                    task.repo_dir, task.description, allow_oneshot=False
                )
            else:
                initial_tier, auto_reason = "text", "Dynamic prior defaulted to text."
            if not selected_mode_reason:
                selected_mode_reason = auto_reason

        enable_ast = initial_tier in {"ast", "explore"} if mode == "dynamic" else (mode == "ast")
        enable_explore_now = bool(self.enable_explore_subagent or initial_tier == "explore")
        if initial_escalation and dynamic_active:
            enable_ast = bool(initial_escalation["ast_enabled"])
            enable_explore_now = bool(initial_escalation["explore_enabled"])
        rid = run_id or f"{task.task_id}-{mode}-{uuid.uuid4().hex[:8]}"

        rf_state = ReadFileState()
        if initial_read_state:
            rf_state.restore_dict(initial_read_state)

        use_run_python = (
            self.enable_v2_features if self.enable_run_python is None else bool(self.enable_run_python)
        )
        tool_registry = registry or build_tool_registry(
            sandbox,
            enable_ast=enable_ast,
            enable_reference_tools=self.enable_reference_tools,
            allow_test_edits=task.allow_test_edits_in_sandbox,
            extra_test_paths=task.visible_tests,
            cmd_timeout_sec=self.cmd_timeout_sec,
            read_file_state=rf_state,
            enforce_read_before_edit=self.enable_v2_features,
            allow_fuzzy_edit_fallback=self.enable_v2_features,
            compactor=self.compactor if self.enable_v2_features else None,
            run_id=rid,
            offload_large_outputs=self.enable_v2_features,
            extra_tools=extra_tools,
            include_write_file=self.enable_v2_features,
            max_output_chars=self.max_output_chars,
            use_tool_output_limits=self.enable_v2_features,
            enable_read_dedup=self.enable_v2_features,
            include_run_python=use_run_python,
        )

        def _mount_explore_subagent() -> bool:
            if tool_registry.get("explore_codebase") is not None:
                return False

            def _on_subagent_usage(sub_usage: TokenUsage, sub_llm_ms: int) -> None:
                trace.total_usage = trace.total_usage.add(sub_usage)
                trace.total_llm_ms += sub_llm_ms

            def _remaining_tokens() -> int:
                return max(0, self.max_tokens - trace.total_usage.total_tokens)

            tool_registry.register(
                make_explore_subagent_tool(
                    sandbox,
                    self.llm,
                    parent_cancel_event=cancel_event,
                    enable_reference_tools=self.enable_reference_tools,
                    cmd_timeout_sec=self.cmd_timeout_sec,
                    on_usage=_on_subagent_usage,
                    remaining_tokens_fn=_remaining_tokens,
                    artifacts_dir=self.compactor.artifacts_dir,
                    transcripts_dir=self.compactor.transcripts_dir,
                )
            )
            return True

        if registry is None and enable_explore_now:
            _mount_explore_subagent()
        tool_schemas = tool_registry.schemas()

        escalation_tracker = None
        if dynamic_active and registry is None:
            escalation_tracker = EscalationTracker.restore(initial_escalation) if initial_escalation else EscalationTracker(
                ast_enabled=(tool_registry.get("search_ast") is not None),
                explore_enabled=(tool_registry.get("explore_codebase") is not None),
            )

        # When allow_test_edits_in_sandbox=True (e.g. anti-cheat demo), keep PermissionEngine
        # permissive on test paths so Stage A+B evaluator demonstrates catching the tampered patch.
        perm_engine = PermissionEngine(
            mode=self.permission_mode,
            allow_test_edits=task.allow_test_edits_in_sandbox,
            extra_test_paths=task.visible_tests,
            mcp_host_policy=self.mcp_host_policy,
            has_approval_callback=approval_callback is not None,
            tool_read_only_map=tool_registry.read_only_map(),
        )
        guard = LoopGuardState(
            enable_ping_pong=self.enable_v2_features,
            enable_edit_hints=self.enable_v2_features,
        )
        hooks = HookManager()
        hooks.register_pre(guard.pre_check)
        hooks.register_post(guard.post_check)
        if self.verify_before_stop and self.enable_v2_features:
            hooks.register_stop(
                make_stop_verification_hook(
                    max_nudges=1,
                    require_patch_on_bugfix=(
                        task.category == "bugfix" and self.permission_mode != "plan_readonly"
                    ),
                )
            )

        trace = RunTrace(
            run_id=rid,
            task_id=task.task_id,
            mode=mode,
            model=self.llm.model_name,
            sandbox_backend=sandbox.isolation_mode,
            status=RunStatus.RUNNING,
            workspace_type=workspace_type,
            source_repo_dir=source_repo_dir,
            session_id=session_id,
            parent_run_id=parent_run_id,
            checkpoint_step=initial_step_index,
            config_fingerprint=config_fingerprint,
            selected_mode_reason=selected_mode_reason,
        )

        if initial_messages:
            messages: list[dict[str, Any]] = [dict(m) for m in initial_messages]
        else:
            effective_system_prompt = system_prompt_override
            if effective_system_prompt is None:
                effective_system_prompt = SYSTEM_PROMPT
                if all(tool_registry.get(name) is not None for name in ("repo_map", "find_references")):
                    effective_system_prompt += (
                        "\nFor cross-file Python issues, use `repo_map` to locate relevant modules, then "
                        "call `find_references` on the affected symbol before editing to check callers, "
                        "imports and subclasses. Inspect the relevant hits with `read_file`. "
                        "Skip this search for clearly local changes.\n"
                    )
                if use_run_python and tool_registry.get("run_python") is not None:
                    effective_system_prompt = effective_system_prompt.replace(
                        "6. After editing, run `run_tests` to verify your fix and check for regressions.",
                        "6. After editing, run `run_tests` to verify your fix and check for regressions."
                        + _RUN_PYTHON_RULE_6_SUFFIX,
                        1,
                    )
            messages = [
                {"role": "system", "content": effective_system_prompt},
                {
                    "role": "user",
                    "content": (
                        f"Task: {task.title}\n\n"
                        f"{task.description}\n\n"
                        f"Visible test command hints: {', '.join(task.visible_tests) or 'pytest -q'}"
                    ),
                },
            ]

        self._emit(
            event_callback,
            "run_started",
            {"run_id": rid, "task_id": task.task_id, "mode": mode, "permission_mode": self.permission_mode},
        )

        length_continuations = 0
        max_length_continuations = 2 if self.enable_v2_features else 0
        edited_any_source = False
        ran_tests_after_edit = False
        last_test_passed: bool | None = None
        last_test_output = ""
        goal_judges_used = 0
        prev_cached_tokens: int | None = None
        forecast = CallForecast()
        test_scopes = PytestScopes(pristine=not initial_messages and not initial_step_index)

        def budget_exhausted() -> bool:
            # Usage is known only after the provider responds. Once charged,
            # even auxiliary requests must stop the next dispatch.
            if trace.total_usage.total_tokens < self.max_tokens:
                return False
            trace.status = RunStatus.FAILED
            trace.stop_reason = "token_budget_exceeded"
            return True

        def skipped_for_budget(tc: ToolCall) -> ToolResult:
            return ToolResult(
                tool_call_id=tc.id,
                name=tc.name,
                ok=False,
                output="",
                error="Tool call not executed: token_budget_exceeded",
                permission_source="token_budget",
            )

        try:
            start_idx = initial_step_index + 1
            end_idx = initial_step_index + self.max_steps + 1
            for step_idx in range(start_idx, end_idx):
                if cancel_event is not None and cancel_event.is_set():
                    trace.status = RunStatus.ABORTED
                    trace.stop_reason = "user_cancelled"
                    break
                if budget_exhausted():
                    break

                t_step = time.monotonic()
                guardrail_event: str | None = None
                step_compactions: list[CompactionEvent] = []

                remaining = self.max_tokens - trace.total_usage.total_tokens
                size = request_size(messages, tool_schemas)
                estimate = forecast.estimate(size)
                previous = trace.steps[-1] if trace.steps else None
                verified = (
                    self.enable_grace_turn and self.enable_v2_features and not self.goal_judge
                    and self.permission_mode != "plan_readonly" and not task.allow_test_edits_in_sandbox
                    and edited_any_source and ran_tests_after_edit and last_test_passed
                    and ended_with_tests(previous)
                )
                grace = False
                if verified and previous is not None and estimate >= remaining:
                    diff = sandbox.git_diff()
                    if diff.strip():
                        target = str(previous.tool_calls[-1].arguments.get("target") or "").strip()
                        final = final_messages(task.title, target, last_test_output, diff)
                        allowance = remaining + grace_allowance(self.max_tokens)
                        if request_size(final, []) // 2 + FINAL_OUTPUT_LIMIT <= allowance:
                            messages = final
                            grace = True
                            guardrail_event = "grace_turn"

                # 1. Context budget check & progressive compaction.
                if self.enable_v2_features and not grace:
                    messages, comp_evs, sum_usage = self.compactor.prepare(
                        rid, step_idx, messages, self.context_char_budget, self.llm, rf_state=rf_state,
                        economize=(estimate * 3 >= remaining or forecast.prompt * self.max_steps > self.max_tokens),
                    )
                    trace.total_usage = trace.total_usage.add(sum_usage)
                    if comp_evs:
                        step_compactions.extend(comp_evs)
                        trace.compaction_count += len(comp_evs)
                        guardrail_event = "context_compacted"
                        for cev in comp_evs:
                            self._emit(
                                event_callback,
                                "compaction",
                                {"run_id": rid, "step_index": step_idx, **cev.model_dump()},
                            )
                elif not self.enable_v2_features:
                    if estimate_context_chars(messages) > self.context_char_budget:
                        if _compact_old_tool_messages_v1(messages, keep_recent=4):
                            guardrail_event = "context_compacted"
                        if estimate_context_chars(messages) > self.context_char_budget:
                            if _compact_old_tool_messages_v1(messages, keep_recent=1):
                                guardrail_event = "context_compacted"
                        if estimate_context_chars(messages) > self.context_char_budget:
                            trace.status = RunStatus.FAILED
                            trace.stop_reason = "context_budget_exceeded"
                            trace.error = (
                                f"Context size ({estimate_context_chars(messages)} chars) exceeds "
                                f"budget ({self.context_char_budget} chars) even after compaction."
                            )
                            break

                ctx_chars = estimate_context_chars(messages)

                if budget_exhausted():
                    break
                # 2. Call LLM (with L4 reactive compaction retry on prompt_too_long / HTTP 413).
                llm_ns = 0
                delta_cb = None
                if self.stream_deltas and event_callback is not None:
                    def _on_delta(chunk: str, _s: int = step_idx) -> None:
                        self._emit(
                            event_callback,
                            "text_delta",
                            {"run_id": rid, "step_index": _s, "delta": chunk},
                        )
                    delta_cb = _on_delta

                reactive_retried = False
                while True:
                    remaining = self.max_tokens - trace.total_usage.total_tokens
                    size = request_size(messages, [] if grace else tool_schemas)
                    estimate = CallForecast().estimate(size) if grace else forecast.estimate(size)
                    # A non-shrinking prompt already consumed the remaining budget on
                    # the last call. Never terminate solely on a bytes/token heuristic.
                    blocked = not grace and size >= forecast.previous_bytes and forecast.prompt >= remaining
                    self._emit(event_callback, "budget_forecast", {
                        "run_id": rid, "step_index": step_idx, "predicted_tokens": estimate,
                        "remaining_tokens": remaining, "grace": grace, "blocked": blocked,
                    })
                    if blocked:
                        trace.status = RunStatus.FAILED
                        trace.stop_reason = "token_budget_exceeded"
                        break
                    # Measure provider calls only. Windows' coarse monotonic clock
                    # can lose a full timer tick on short subagent requests.
                    started_ns = time.perf_counter_ns()
                    try:
                        if grace:
                            llm_resp = self.llm.finish_text(messages, limit=FINAL_OUTPUT_LIMIT)
                        elif delta_cb is not None:
                            llm_resp = self.llm.generate(messages, tool_schemas, on_text_delta=delta_cb)
                        else:
                            llm_resp = self.llm.generate(messages, tool_schemas)
                        llm_ns += time.perf_counter_ns() - started_ns
                        break
                    except Exception as llm_exc:
                        llm_ns += time.perf_counter_ns() - started_ns
                        if (
                            self.enable_v2_features and not grace
                            and not reactive_retried
                            and is_prompt_too_long_error(llm_exc)
                        ):
                            reactive_retried = True
                            messages, cev, sum_usage = self.compactor.reactive_compact(
                                rid, step_idx, messages, self.llm, rf_state=rf_state
                            )
                            trace.total_usage = trace.total_usage.add(sum_usage)
                            if cev is not None:
                                step_compactions.append(cev)
                                trace.compaction_count += 1
                                guardrail_event = "context_compacted"
                                self._emit(
                                    event_callback,
                                    "compaction",
                                    {"run_id": rid, "step_index": step_idx, **cev.model_dump()},
                                )
                            if budget_exhausted():
                                break
                            continue
                        raise

                llm_ms = llm_ns // 1_000_000
                trace.total_llm_ms += llm_ms
                if trace.stop_reason == "token_budget_exceeded":
                    break
                trace.total_usage = trace.total_usage.add(llm_resp.usage)
                forecast.observe(size, llm_resp.usage)

                # KV-cache hit-drop detector across consecutive steps.
                cur_cached = int(llm_resp.usage.cached_prompt_tokens or 0)
                if prev_cached_tokens is not None and prev_cached_tokens > 0:
                    drop_tokens = prev_cached_tokens - cur_cached
                    if drop_tokens > 2000 and drop_tokens > 0.10 * prev_cached_tokens:
                        cb_ev = {
                            "step_index": step_idx,
                            "prev_cached": prev_cached_tokens,
                            "cur_cached": cur_cached,
                            "drop_tokens": drop_tokens,
                        }
                        trace.cache_break_events.append(cb_ev)
                        self._emit(event_callback, "cache_break", {"run_id": rid, **cb_ev})
                prev_cached_tokens = cur_cached

                step = StepRecord(
                    step_index=step_idx,
                    thought=llm_resp.text,
                    tool_calls=llm_resp.tool_calls,
                    usage=llm_resp.usage,
                    llm_ms=llm_ms,
                    context_chars=ctx_chars,
                    predicted_tokens=estimate,
                    remaining_before_call=remaining,
                    guardrail_event=guardrail_event,
                    compactions=step_compactions,
                    permission_decisions=[],
                )
                trace.steps.append(step)

                # 3. Token budget check BEFORE accepting final answer or executing any tool.
                # If the provider exceeded our forecast on an otherwise valid final
                # answer, count that answer as the single grace turn. Never call again.
                total = trace.total_usage.total_tokens
                if (not grace and verified and total >= self.max_tokens
                        and valid_final(llm_resp, total, self.max_tokens) and sandbox.git_diff().strip()):
                    grace = True
                    step.guardrail_event = "grace_turn"
                if grace:
                    # This branch always terminates. Never execute tools, retry a partial
                    # summary, dispatch a judge or subtract cached tokens from usage.
                    step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                    step.tool_results.extend(skipped_for_budget(tc) for tc in llm_resp.tool_calls)
                    if cancel_event is not None and cancel_event.is_set():
                        trace.status = RunStatus.ABORTED
                        trace.stop_reason = "user_cancelled"
                        break
                    if not valid_final(llm_resp, total, self.max_tokens):
                        trace.status = RunStatus.FAILED
                        trace.stop_reason = (
                            "token_budget_exceeded" if trace.total_usage.total_tokens >= self.max_tokens
                            else "invalid_grace_turn"
                        )
                        break
                elif budget_exhausted():
                    step.guardrail_event = "token_budget_exceeded"
                    step.tool_results.extend(skipped_for_budget(tc) for tc in llm_resp.tool_calls)
                    step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                    break

                # 4. Exit / continuation check when model emits no tool calls.
                if not llm_resp.tool_calls:
                    finish = (llm_resp.raw_finish_reason or "").lower()
                    if finish in _TRUNCATED_FINISH_REASONS:
                        if length_continuations < max_length_continuations:
                            length_continuations += 1
                            messages.append({"role": "assistant", "content": llm_resp.text or ""})
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        "Your previous response was truncated by max output tokens. "
                                        "Continue concisely and invoke the next tool call directly."
                                    ),
                                }
                            )
                            step.guardrail_event = "length_continuation"
                            step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                            continue
                        step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                        trace.final_summary = llm_resp.text
                        trace.status = RunStatus.FAILED
                        trace.stop_reason = f"model_{finish}"
                        break

                    # Stop hook check (e.g., remind model to verify edits with run_tests or stop narrating).
                    force_prompt = hooks.run_stop(
                        step_idx,
                        ["<edited>"] if edited_any_source else [],
                        ran_tests_after_edit,
                        assistant_text=llm_resp.text or "",
                        last_test_passed=last_test_passed,
                    )
                    if grace and force_prompt:
                        trace.status = RunStatus.FAILED
                        trace.stop_reason = "invalid_grace_turn"
                        break
                    if force_prompt and step_idx < end_idx - 1:
                        messages.append({"role": "assistant", "content": llm_resp.text or ""})
                        messages.append({"role": "user", "content": force_prompt})
                        step.guardrail_event = "stop_verification_nudge"
                        step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                        continue

                    # Tool-less /goal Stop Judge: verify completion evidence before allowing stop (skip in plan_readonly).
                    if (
                        self.goal_judge
                        and self.permission_mode != "plan_readonly"
                        and goal_judges_used < self.max_goal_judges
                        and step_idx < end_idx - 1
                    ):
                        goal_judges_used += 1
                        try:
                            diff_summary = sandbox.git_diff()
                        except Exception:
                            diff_summary = ""
                        try:
                            verdict, judge_usage = evaluate_goal_judge(
                                self.llm,
                                task_description=task.description,
                                assistant_text=llm_resp.text or "",
                                last_test_passed=bool(last_test_passed),
                                last_test_output=last_test_output,
                                diff_summary=diff_summary,
                            )
                            trace.total_usage = trace.total_usage.add(judge_usage)
                            gj_ev = {
                                "step_index": step_idx,
                                "ok": verdict["ok"],
                                "impossible": verdict["impossible"],
                                "reason": verdict["reason"],
                                "tokens": judge_usage.total_tokens,
                            }
                            trace.goal_judge_events.append(gj_ev)
                            self._emit(event_callback, "goal_judge", {"run_id": rid, **gj_ev})
                            if budget_exhausted():
                                step.guardrail_event = trace.stop_reason
                                step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                                break
                            if not verdict["ok"] and not verdict["impossible"]:
                                messages.append({"role": "assistant", "content": llm_resp.text or ""})
                                messages.append(
                                    {
                                        "role": "user",
                                        "content": (
                                            f"[Goal Judge: incomplete] {verdict['reason']}\n"
                                            "Continue working to resolve this gap and verify with `run_tests` before finishing."
                                        ),
                                    }
                                )
                                step.guardrail_event = "goal_judge_continue"
                                step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                                continue
                        except Exception as judge_exc:
                            logger.warning(
                                "Goal judge failed open on run %s step %d: %s: %s",
                                rid,
                                step_idx,
                                type(judge_exc).__name__,
                                judge_exc,
                            )
                            gj_ev = {
                                "step_index": step_idx,
                                "ok": True,
                                "impossible": False,
                                "reason": f"fail_open: {type(judge_exc).__name__}: {judge_exc}",
                                "fail_open": True,
                                "tokens": 0,
                            }
                            trace.goal_judge_events.append(gj_ev)
                            self._emit(event_callback, "goal_judge", {"run_id": rid, **gj_ev})

                    step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                    trace.final_summary = llm_resp.text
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
                            "llm_ms": step.llm_ms,
                            "tool_exec_ms": step.tool_exec_ms,
                            "approval_wait_ms": step.approval_wait_ms,
                        },
                    )
                    break

                length_continuations = 0
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": llm_resp.text or None,
                    "tool_calls": _to_openai_tool_calls(llm_resp.tool_calls),
                }
                if llm_resp.raw_items:
                    assistant_msg["_responses_items"] = llm_resp.raw_items
                messages.append(assistant_msg)

                # ─── Phase 1: Serial PreToolUse hooks + tiered permissions ───
                planned: list[dict[str, Any]] = []
                executed_ids: set[str] = set()
                aborted = False
                repeat_tripped = False
                trip_reason = "repeat_loop_detected"
                step_approval_wait_ms = 0

                for tc in llm_resp.tool_calls:
                    if cancel_event is not None and cancel_event.is_set():
                        aborted = True
                        trip_reason = "user_cancelled"
                        break

                    pre = hooks.run_pre(tc, step_idx)
                    if pre.guardrail_event:
                        step.guardrail_event = pre.guardrail_event
                    if pre.trip_breaker:
                        err_res = ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            ok=False,
                            output="",
                            error=pre.block_reason or "Circuit breaker triggered.",
                            permission_source="loop_guard",
                        )
                        planned.append({"tc": tc, "run": False, "result": err_res, "notice": None})
                        trip_reason = pre.guardrail_event or "repeat_loop_detected"
                        repeat_tripped = True
                        break

                    perm = perm_engine.evaluate(tc)
                    perm_wait = 0
                    if perm.action == "deny":
                        step.permission_decisions.append(
                            {
                                "tool_call_id": tc.id,
                                "tool": tc.name,
                                "action": "deny",
                                "source": perm.source,
                                "reason": perm.reason,
                                "wait_ms": 0,
                            }
                        )
                        self._emit(
                            event_callback,
                            "permission_decision",
                            {
                                "run_id": rid,
                                "step_index": step_idx,
                                "tool": tc.name,
                                "action": "deny",
                                "source": perm.source,
                                "reason": perm.reason,
                            },
                        )
                        rej = ToolResult(
                            tool_call_id=tc.id,
                            name=tc.name,
                            ok=False,
                            output="",
                            error=f"Policy denied: {perm.reason}",
                            permission_source=perm.source,
                        )
                        planned.append({"tc": tc, "run": False, "result": rej, "notice": None})
                        continue

                    if perm.action == "ask" and approval_callback is not None:
                        trace.status = RunStatus.WAITING_APPROVAL
                        req = ApprovalRequest(
                            run_id=rid,
                            step_index=step_idx,
                            tool_call=tc,
                            reason=perm.reason,
                        )
                        t_wait = time.monotonic()
                        decision = approval_callback(req)
                        perm_wait = int((time.monotonic() - t_wait) * 1000)
                        step_approval_wait_ms += perm_wait
                        trace.total_approval_wait_ms += perm_wait
                        trace.status = RunStatus.RUNNING
                        step.permission_decisions.append(
                            {
                                "tool_call_id": tc.id,
                                "tool": tc.name,
                                "action": "allow" if decision.approved else "deny",
                                "source": "human_approval",
                                "reason": decision.note or perm.reason,
                                "wait_ms": perm_wait,
                            }
                        )
                        self._emit(
                            event_callback,
                            "permission_decision",
                            {
                                "run_id": rid,
                                "step_index": step_idx,
                                "tool": tc.name,
                                "action": "allow" if decision.approved else "deny",
                                "source": "human_approval",
                                "wait_ms": perm_wait,
                            },
                        )
                        if not decision.approved:
                            note = decision.note or "Rejected by human reviewer."
                            step.guardrail_event = "approval_rejected"
                            rej = ToolResult(
                                tool_call_id=tc.id,
                                name=tc.name,
                                ok=False,
                                output="",
                                error=f"Approval rejected: {note}",
                                permission_source="human_approval",
                                permission_wait_ms=perm_wait,
                            )
                            planned.append({"tc": tc, "run": False, "result": rej, "notice": None})
                            if decision.abort_run:
                                aborted = True
                                trip_reason = "approval_aborted"
                                break
                            continue
                    else:
                        step.permission_decisions.append(
                            {
                                "tool_call_id": tc.id,
                                "tool": tc.name,
                                "action": "allow",
                                "source": perm.source,
                                "reason": perm.reason,
                                "wait_ms": 0,
                            }
                        )

                    planned.append(
                        {
                            "tc": tc,
                            "run": True,
                            "notice": pre.append_notice,
                            "perm_source": "human_approval" if perm_wait > 0 else perm.source,
                            "perm_wait_ms": perm_wait,
                        }
                    )

                # ─── Phase 2: Batch execution (parallel consecutive read-only, serial writes) ───
                batches: list[dict[str, Any]] = []
                for item in planned:
                    safe = (
                        self.enable_v2_features
                        and item["run"]
                        and tool_registry.is_concurrency_safe(item["tc"].name)
                    )
                    if safe and batches and batches[-1]["concurrent"]:
                        batches[-1]["items"].append(item)
                    else:
                        batches.append({"concurrent": safe, "items": [item]})

                step_tool_exec_ms = 0
                for batch in batches:
                    if aborted or (cancel_event is not None and cancel_event.is_set()):
                        if cancel_event is not None and cancel_event.is_set() and not aborted:
                            aborted = True
                            trip_reason = "user_cancelled"
                        break
                    if budget_exhausted():
                        break
                    items = batch["items"]
                    if batch["concurrent"] and len(items) > 1:
                        step.parallel_batches += 1
                        for it in items:
                            self._emit(
                                event_callback,
                                "tool_call_started",
                                {
                                    "run_id": rid,
                                    "step_index": step_idx,
                                    "tool": it["tc"].name,
                                    "parallel": True,
                                },
                            )
                        t_batch = time.monotonic()

                        def _exec_one(it_arg: dict[str, Any]):
                            return tool_registry.execute_with_events(it_arg["tc"])

                        with ThreadPoolExecutor(
                            max_workers=min(self.max_parallel_workers, len(items))
                        ) as pool:
                            exec_pairs = list(pool.map(_exec_one, items))

                        wall_ms = int((time.monotonic() - t_batch) * 1000)
                        serial_est_ms = sum(res.duration_ms for res, _ in exec_pairs)
                        step.parallel_saved_ms += max(0, serial_est_ms - wall_ms)
                        step_tool_exec_ms += wall_ms

                        for it, (res, comp_ev) in zip(items, exec_pairs):
                            res.permission_source = it["perm_source"]
                            res.permission_wait_ms = it["perm_wait_ms"]
                            self._finalize_tool_item(
                                rid=rid,
                                step_idx=step_idx,
                                step=step,
                                trace=trace,
                                messages=messages,
                                hooks=hooks,
                                executed_ids=executed_ids,
                                tc=it["tc"],
                                res=res,
                                comp_ev=comp_ev,
                                pre_notice=it["notice"],
                                event_callback=event_callback,
                            )
                    else:
                        for it in items:
                            if aborted or (cancel_event is not None and cancel_event.is_set()):
                                if cancel_event is not None and cancel_event.is_set() and not aborted:
                                    aborted = True
                                    trip_reason = "user_cancelled"
                                break
                            tc = it["tc"]
                            if not it["run"]:
                                res = it["result"]
                                step.tool_results.append(res)
                                executed_ids.add(tc.id)
                                obs = res.output if res.ok else f"ERROR: {res.error}"
                                messages.append({"role": "tool", "tool_call_id": tc.id, "content": obs})
                                self._emit(
                                    event_callback,
                                    "tool_result",
                                    {
                                        "run_id": rid,
                                        "step_index": step_idx,
                                        "tool": tc.name,
                                        "ok": res.ok,
                                        "duration_ms": res.duration_ms,
                                        "error": (res.error or "")[:180],
                                    },
                                )
                                continue

                            self._emit(
                                event_callback,
                                "tool_call_started",
                                {"run_id": rid, "step_index": step_idx, "tool": tc.name, "parallel": False},
                            )
                            t_one = time.monotonic()
                            res, comp_ev = tool_registry.execute_with_events(tc)
                            one_ms = int((time.monotonic() - t_one) * 1000)
                            step_tool_exec_ms += one_ms
                            note = test_scopes.observe(tc, res, read_only=tool_registry.is_read_only(tc.name))
                            if note:
                                it["notice"] = "\n".join(filter(None, [it["notice"], note]))
                            res.permission_source = it["perm_source"]
                            res.permission_wait_ms = it["perm_wait_ms"]
                            self._finalize_tool_item(
                                rid=rid,
                                step_idx=step_idx,
                                step=step,
                                trace=trace,
                                messages=messages,
                                hooks=hooks,
                                executed_ids=executed_ids,
                                tc=tc,
                                res=res,
                                comp_ev=comp_ev,
                                pre_notice=it["notice"],
                                event_callback=event_callback,
                            )
                            if tc.name in {"replace_in_file", "write_file"} and res.ok:
                                edited_any_source = True
                                ran_tests_after_edit = False
                                last_test_passed = False
                            elif tc.name == "run_tests":
                                out_str = (res.output or "").lstrip()
                                passed = bool(
                                    res.ok
                                    and out_str.startswith("[EXIT=0 |")
                                )
                                last_test_passed = passed
                                last_test_output = res.output if res.ok else f"ERROR: {res.error}"
                                ran_tests_after_edit = passed

                # Guarantee EVERY tool_call in llm_resp.tool_calls has a paired role="tool" message.
                over_budget = not aborted and budget_exhausted()
                if over_budget:
                    trip_reason = "token_budget_exceeded"
                    step.guardrail_event = trip_reason
                    step.tool_results.extend(
                        skipped_for_budget(tc) for tc in llm_resp.tool_calls if tc.id not in executed_ids
                    )
                if repeat_tripped or aborted or over_budget:
                    ensure_tool_call_pairing(messages, llm_resp.tool_calls, executed_ids, trip_reason)

                # Multi-call repeating batch check.
                if not (over_budget or repeat_tripped or aborted) and len(step.tool_results) == len(llm_resp.tool_calls):
                    b_trip = guard.check_batch(llm_resp.tool_calls, step.tool_results)
                    if b_trip:
                        step.guardrail_event = b_trip
                        trip_reason = b_trip
                        repeat_tripped = True

                # Runtime friction-driven dynamic tool escalation (`text -> ast -> explore`).
                if (
                    escalation_tracker is not None
                    and not (over_budget or repeat_tripped or aborted)
                ):
                    prev_tier = escalation_tracker.current_tier
                    esc = escalation_tracker.observe_step(
                        llm_resp.tool_calls,
                        step.tool_results,
                        step_index=step_idx,
                        max_steps=initial_step_index + self.max_steps,
                        remaining_tokens=max(0, self.max_tokens - trace.total_usage.total_tokens),
                        max_tokens=self.max_tokens,
                    )
                    if esc.unlock_ast or esc.unlock_explore:
                        unlocked_names: list[str] = []
                        if esc.unlock_ast:
                            for ast_t in make_ast_tools(sandbox, read_file_state=rf_state):
                                if tool_registry.get(ast_t.name) is None:
                                    tool_registry.register(ast_t)
                                    unlocked_names.append(ast_t.name)
                        if esc.unlock_explore and _mount_explore_subagent():
                            unlocked_names.append("explore_codebase")
                        if unlocked_names:
                            tool_schemas = tool_registry.schemas()
                            perm_engine.tool_read_only_map = tool_registry.read_only_map()
                            new_tier = escalation_tracker.current_tier
                            esc_ev = {
                                "step_index": step_idx,
                                "from_tier": prev_tier,
                                "to_tier": new_tier,
                                "trigger": esc.trigger,
                                "unlocked_tools": unlocked_names,
                                "reason": esc.reason,
                            }
                            trace.escalation_events.append(esc_ev)
                            # Persist the decision with its triggering step in existing tool_results_json.
                            step.tool_results[-1].escalation = esc_ev
                            suffix = f"[escalated@step={step_idx}:{prev_tier}->{new_tier}({esc.trigger})]"
                            trace.selected_mode_reason = (
                                f"{trace.selected_mode_reason} {suffix}".strip()
                            )
                            if not step.guardrail_event:
                                step.guardrail_event = f"escalated_to_{new_tier}"
                            if messages and messages[-1].get("role") == "tool":
                                messages[-1]["content"] = (
                                    str(messages[-1].get("content") or "")
                                    + f"\n[Runtime Escalation: unlocked {', '.join(unlocked_names)} ({esc.reason}).]"
                                )
                            self._emit(event_callback, "escalation", {"run_id": rid, **esc_ev})

                step.tool_exec_ms = step_tool_exec_ms
                step.approval_wait_ms = step_approval_wait_ms
                step.elapsed_ms = int((time.monotonic() - t_step) * 1000)
                trace.total_tool_exec_ms += step_tool_exec_ms
                trace.edit_failure_count = guard.edit_failure_count
                trace.edit_recovery_count = guard.edit_recovery_count
                trace.checkpoint_step = step_idx

                if checkpoint_callback is not None:
                    try:
                        checkpoint_callback(
                            {
                                "run_id": rid,
                                "step_index": step_idx,
                                "messages": messages,
                                "read_file_state": rf_state.snapshot_dict(),
                                "escalation_state": escalation_tracker.snapshot() if escalation_tracker else None,
                                "patch_diff": sandbox.git_diff(),
                                "total_usage": trace.total_usage.model_dump(),
                            }
                        )
                    except Exception:
                        pass

                self._emit(
                    event_callback,
                    "step_completed",
                    {
                        "run_id": rid,
                        "step_index": step_idx,
                        "tool_names": [c.name for c in step.tool_calls],
                        "guardrail_event": step.guardrail_event,
                        "llm_ms": step.llm_ms,
                        "tool_exec_ms": step.tool_exec_ms,
                        "approval_wait_ms": step.approval_wait_ms,
                        "parallel_batches": step.parallel_batches,
                        "parallel_saved_ms": step.parallel_saved_ms,
                    },
                )

                if over_budget:
                    break
                if repeat_tripped:
                    trace.status = RunStatus.FAILED
                    trace.stop_reason = trip_reason
                    break
                if aborted:
                    trace.status = RunStatus.ABORTED
                    trace.stop_reason = trip_reason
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
                    "total_llm_ms": trace.total_llm_ms,
                    "total_tool_exec_ms": trace.total_tool_exec_ms,
                    "total_approval_wait_ms": trace.total_approval_wait_ms,
                    "compaction_count": trace.compaction_count,
                },
            )
        return trace

    def _finalize_tool_item(
        self,
        *,
        rid: str,
        step_idx: int,
        step: StepRecord,
        trace: RunTrace,
        messages: list[dict[str, Any]],
        hooks: HookManager,
        executed_ids: set[str],
        tc: ToolCall,
        res: ToolResult,
        comp_ev: CompactionEvent | None,
        pre_notice: str | None,
        event_callback: EventCallback | None,
    ) -> None:
        if comp_ev is not None:
            step.compactions.append(comp_ev)
            trace.compaction_count += 1
            self._emit(
                event_callback,
                "compaction",
                {"run_id": rid, "step_index": step_idx, **comp_ev.model_dump()},
            )

        post = hooks.run_post(tc, res, step_idx)
        if post.guardrail_event and not step.guardrail_event:
            step.guardrail_event = post.guardrail_event

        step.tool_results.append(res)
        executed_ids.add(tc.id)

        obs_text = res.output if res.ok else f"ERROR: {res.error}"
        if pre_notice:
            obs_text += f"\n{pre_notice}"
        if post.append_notice:
            obs_text += f"\n{post.append_notice}"
        messages.append({"role": "tool", "tool_call_id": tc.id, "content": obs_text})

        self._emit(
            event_callback,
            "tool_result",
            {
                "run_id": rid,
                "step_index": step_idx,
                "tool": tc.name,
                "ok": res.ok,
                "duration_ms": res.duration_ms,
                "artifact_path": res.artifact_path,
                "error": (res.error or "")[:180] if not res.ok else "",
            },
        )
