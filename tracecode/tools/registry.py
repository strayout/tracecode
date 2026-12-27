from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tracecode.models import CompactionEvent, ToolCall, ToolResult
from tracecode.tools.pytest_scope import failure_digest

if TYPE_CHECKING:
    from tracecode.runtime.context import ContextCompactor

MAX_OUTPUT_CHARS = 6000


def truncate_output(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    if max_chars <= 32:
        return text[:max_chars], True
    marker_est = len(f"\n\n... [truncated {len(text)} chars] ...\n\n")
    budget = max(0, max_chars - marker_est)
    if budget <= 0:
        return text[:max_chars], True
    head = int(budget * 0.65)
    tail = budget - head
    omitted = len(text) - head - tail
    marker = f"\n\n... [truncated {omitted} chars] ...\n\n"
    result = f"{text[:head]}{marker}{text[-tail:] if tail > 0 else ''}"
    if len(result) > max_chars:
        result = result[:max_chars]
    return result, True


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], str]
    sensitive: bool = False
    read_only: bool = False
    concurrency_safe: bool = False
    output_limit: int | None = None

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(
        self,
        max_output_chars: int = MAX_OUTPUT_CHARS,
        *,
        compactor: ContextCompactor | None = None,
        run_id: str | None = None,
        offload_large_outputs: bool = True,
    ) -> None:
        self._tools: dict[str, ToolDef] = {}
        self.max_output_chars = max_output_chars
        self.compactor = compactor
        self.run_id = run_id
        self.offload_large_outputs = offload_large_outputs

    def register(self, tool_def: ToolDef) -> None:
        self._tools[tool_def.name] = tool_def

    def get(self, name: str) -> ToolDef | None:
        return self._tools.get(name)

    def all_tools(self) -> list[ToolDef]:
        return list(self._tools.values())

    def schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai_schema() for t in self._tools.values()]

    def is_sensitive(self, name: str) -> bool:
        t = self._tools.get(name)
        return bool(t.sensitive) if t else False

    def is_read_only(self, name: str) -> bool:
        t = self._tools.get(name)
        return bool(t.read_only) if t else False

    def is_concurrency_safe(self, name: str) -> bool:
        t = self._tools.get(name)
        return bool(t.concurrency_safe) if t else False

    def read_only_map(self) -> dict[str, bool]:
        return {name: t.read_only for name, t in self._tools.items()}

    def execute_with_events(self, call: ToolCall) -> tuple[ToolResult, CompactionEvent | None]:
        t0 = time.monotonic()
        tool = self._tools.get(call.name)
        if tool is None:
            return (
                ToolResult(
                    tool_call_id=call.id,
                    name=call.name,
                    ok=False,
                    output="",
                    error=f"Unknown tool: {call.name!r}. Available: {sorted(self._tools)}",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                ),
                None,
            )
        if "_json_error" in call.arguments:
            return (
                ToolResult(
                    tool_call_id=call.id,
                    name=call.name,
                    ok=False,
                    output="",
                    error=f"Invalid JSON arguments for {call.name}: {call.arguments['_json_error'][:300]}",
                    duration_ms=int((time.monotonic() - t0) * 1000),
                ),
                None,
            )
        try:
            raw_output = str(tool.handler(call.arguments))
            comp_ev: CompactionEvent | None = None
            artifact_path: str | None = None
            truncated = False
            eff_limit = tool.output_limit if tool.output_limit is not None else self.max_output_chars
            if (
                self.offload_large_outputs
                and self.compactor is not None
                and self.run_id
                and call.name != "read_artifact"
                and len(raw_output) > eff_limit
            ):
                offloaded, _art_id, comp_ev = self.compactor.offload_large_output(
                    self.run_id, call.id, raw_output, threshold=eff_limit
                )
                if comp_ev is not None:
                    artifact_path = comp_ev.artifact_path
                    # Preserve [EXIT=...] / [TIMEOUT ...] status line above <persisted-output> (M-V3-3).
                    first_line = raw_output.splitlines()[0] if raw_output else ""
                    if first_line.startswith(("[EXIT=", "[TIMEOUT ")):
                        offloaded = f"{first_line}\n{offloaded}"
                # Hard safety net on pathological single-line previews.
                output, truncated = truncate_output(offloaded, eff_limit)
            else:
                output, truncated = truncate_output(raw_output, eff_limit)
            return (
                ToolResult(
                    tool_call_id=call.id,
                    name=call.name,
                    ok=True,
                    output=output,
                    failure_digest=failure_digest(raw_output) if call.name == "run_tests" else None,
                    error=None,
                    truncated=truncated,
                    duration_ms=int((time.monotonic() - t0) * 1000),
                    artifact_path=artifact_path,
                ),
                comp_ev,
            )
        except Exception as exc:
            err_msg, truncated = truncate_output(f"{type(exc).__name__}: {exc}", 1500)
            return (
                ToolResult(
                    tool_call_id=call.id,
                    name=call.name,
                    ok=False,
                    output="",
                    error=err_msg,
                    truncated=truncated,
                    duration_ms=int((time.monotonic() - t0) * 1000),
                ),
                None,
            )

    def execute(self, call: ToolCall) -> ToolResult:
        res, _ = self.execute_with_events(call)
        return res
