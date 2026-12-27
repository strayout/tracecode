from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from tracecode.llm.base import BaseLLMClient
from tracecode.models import TaskSpec, TokenUsage
from tracecode.sandbox.base import SandboxBackend
from tracecode.tools.ast_tools import make_ast_tools
from tracecode.tools.filesystem import ReadFileState, make_filesystem_tools
from tracecode.tools.registry import ToolDef, ToolRegistry

EXPLORE_SYSTEM_PROMPT = """You are TraceCode's isolated read-only codebase exploration subagent.
Your job is to inspect the repository quickly using ONLY read-only tools (`list_files`, `search_text`, `read_file`, `search_ast`, `read_symbol`, `find_references`) and return a concise, high-signal report for the parent coding agent.

Rules:
1. You have NO write or execution tools. Do not attempt to edit files or run tests.
2. Batch independent read-only calls together to minimize turns.
3. Return a concise structured plain-text report containing:
   - Relevant files and exact line ranges
   - Key symbols (classes, functions, call flow)
   - Root-cause hypotheses and concrete edit locations
"""

_ALLOWED_READONLY_FS_TOOLS = frozenset({"list_files", "search_text", "read_file"})


def _build_readonly_explore_registry(sandbox: SandboxBackend, enable_reference_tools: bool = True) -> ToolRegistry:
    reg = ToolRegistry(max_output_chars=8000, offload_large_outputs=False)
    rf_state = ReadFileState()
    for t in make_filesystem_tools(
        sandbox,
        read_file_state=rf_state,
        enforce_read_before_edit=False,
        allow_fuzzy_edit_fallback=False,
        compactor=None,
        run_id=None,
        include_write_file=False,
        use_tool_output_limits=True,
        enable_read_dedup=True,
    ):
        if t.name in _ALLOWED_READONLY_FS_TOOLS:
            reg.register(t)
    for t in make_ast_tools(sandbox):
        if not enable_reference_tools and t.name in {"repo_map", "find_references"}:
            continue
        reg.register(t)
    return reg


def make_explore_subagent_tool(
    sandbox: SandboxBackend,
    llm: BaseLLMClient,
    *,
    parent_cancel_event: threading.Event | None = None,
    enable_reference_tools: bool = True,
    max_steps: int = 4,
    max_tokens: int = 20000,
    cmd_timeout_sec: int = 20,
    on_usage: Callable[[TokenUsage, int], None] | None = None,
    remaining_tokens_fn: Callable[[], int] | None = None,
    artifacts_dir: Any = None,
    transcripts_dir: Any = None,
) -> ToolDef:
    """Create an isolated read-only `explore_codebase` ToolDef backed by an inner AgentRuntime."""

    def explore_handler(args: dict[str, Any]) -> str:
        from tracecode.runtime.loop import AgentRuntime

        query = str(args.get("query", "") or "").strip()
        if not query:
            raise ValueError("'query' must be non-empty.")
        focus_paths = str(args.get("focus_paths", "") or "").strip()

        if parent_cancel_event is not None and parent_cancel_event.is_set():
            return "[Explore Subagent Report | status=aborted]\nCancelled by parent before exploration started."

        ro_registry = _build_readonly_explore_registry(sandbox, enable_reference_tools)
        eff_max_tokens = max(1, int(max_tokens))
        if remaining_tokens_fn is not None:
            rem = int(remaining_tokens_fn())
            if rem <= 0:
                return "[Explore Subagent Report | status=aborted]\nParent token budget exhausted before exploration started."
            eff_max_tokens = min(eff_max_tokens, rem)
        inner_runtime = AgentRuntime(
            llm,
            max_steps=max(1, int(max_steps)),
            max_tokens=eff_max_tokens,
            cmd_timeout_sec=cmd_timeout_sec,
            permission_mode="plan_readonly",
            enable_v2_features=True,
            verify_before_stop=False,
            goal_judge=False,
            enable_explore_subagent=False,
            stream_deltas=False,
            artifacts_dir=artifacts_dir,
            transcripts_dir=transcripts_dir,
        )

        desc_lines = [f"Exploration query: {query}"]
        if focus_paths:
            desc_lines.append(f"Focus paths to inspect first: {focus_paths}")
        desc_lines.append(
            "Report relevant files, symbols, exact line ranges, and root-cause hypotheses concisely."
        )

        sub_task = TaskSpec(
            task_id="explore_subagent",
            title=f"Explore: {query[:60]}",
            description="\n".join(desc_lines),
            repo_dir=".",
            visible_tests=[],
            hidden_tests_dir="",
            category="explore",
        )

        sub_trace = inner_runtime.run(
            sub_task,
            sandbox,
            mode="text",
            registry=ro_registry,
            cancel_event=parent_cancel_event,
            initial_messages=None,
            system_prompt_override=(EXPLORE_SYSTEM_PROMPT.replace("`find_references`", "`find_references`, `repo_map`")
                                    if enable_reference_tools
                                    else EXPLORE_SYSTEM_PROMPT.replace(", `find_references`", "")),
        )
        if on_usage is not None:
            on_usage(sub_trace.total_usage, int(sub_trace.total_llm_ms))

        inspected_files: list[str] = []
        seen_files: set[str] = set()
        fallback_notes: list[str] = []
        for st in sub_trace.steps:
            if st.thought.strip():
                fallback_notes.append(st.thought.strip()[:240])
            for tc in st.tool_calls:
                p = str(tc.arguments.get("path", "") or "").strip()
                if p and p != "." and p not in seen_files:
                    seen_files.add(p)
                    inspected_files.append(p)
            for tr in st.tool_results:
                if tr.ok and tr.name in {"search_ast", "search_text", "find_references"} and tr.output:
                    first_lines = tr.output.splitlines()[:6]
                    for ln in first_lines:
                        if ":" in ln:
                            cand = ln.split(":", 1)[0].strip()
                            if cand and "/" in cand or cand.endswith(".py"):
                                if cand not in seen_files:
                                    seen_files.add(cand)
                                    inspected_files.append(cand)

        findings = (sub_trace.final_summary or "").strip()
        if not findings:
            findings = (
                " | ".join(fallback_notes[-3:])
                if fallback_notes
                else f"(Subagent stopped early: {sub_trace.stop_reason or sub_trace.status.value})"
            )

        usage = sub_trace.total_usage
        lines = [
            (
                f"[Explore Subagent Report | status={sub_trace.status.value} | "
                f"steps={len(sub_trace.steps)} | tokens={usage.total_tokens}]"
            ),
            f"Query: {query}",
        ]
        if focus_paths:
            lines.append(f"Focus paths: {focus_paths}")
        lines.append(f"Files inspected: {', '.join(inspected_files[:20]) if inspected_files else '(none)'}")
        lines.append(f"Findings:\n{findings}")
        lines.append(
            f"Tokens spent: {usage.total_tokens} "
            f"(prompt={usage.prompt_tokens}, completion={usage.completion_tokens}, "
            f"cached={usage.cached_prompt_tokens})"
        )
        return "\n".join(lines)

    return ToolDef(
        name="explore_codebase",
        description=(
            "Launch an isolated read-only subagent with a fresh context window to inspect multiple files, "
            "AST symbols, and call chains without bloating the main conversation. "
            "Returns a concise structured report (files, symbols, line ranges, root-cause hypotheses, tokens spent)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Specific exploration question, bug symptom, or cross-module area to investigate.",
                },
                "focus_paths": {
                    "type": "string",
                    "description": "Optional comma-separated relative paths or directories to prioritize.",
                },
            },
            "required": ["query"],
        },
        handler=explore_handler,
        sensitive=False,
        read_only=True,
        concurrency_safe=False,
    )
