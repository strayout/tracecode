from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tracecode.models import ToolCall, ToolResult

MAX_OUTPUT_CHARS = 6000


def truncate_output(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    head = int(max_chars * 0.65)
    tail = max_chars - head - 80
    omitted = len(text) - head - tail
    return (
        f"{text[:head]}\n\n... [truncated {omitted} chars] ...\n\n{text[-tail:]}",
        True,
    )


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], str]
    sensitive: bool = False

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
    def __init__(self, max_output_chars: int = MAX_OUTPUT_CHARS) -> None:
        self._tools: dict[str, ToolDef] = {}
        self.max_output_chars = max_output_chars

    def register(self, tool_def: ToolDef) -> None:
        self._tools[tool_def.name] = tool_def

    def get(self, name: str) -> ToolDef | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [t.to_openai_schema() for t in self._tools.values()]

    def is_sensitive(self, name: str) -> bool:
        t = self._tools.get(name)
        return bool(t.sensitive) if t else False

    def execute(self, call: ToolCall) -> ToolResult:
        t0 = time.monotonic()
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                output="",
                error=f"Unknown tool: {call.name!r}. Available: {sorted(self._tools)}",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        if "_json_error" in call.arguments:
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                output="",
                error=f"Invalid JSON arguments for {call.name}: {call.arguments['_json_error'][:300]}",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        try:
            raw_output = tool.handler(call.arguments)
            output, truncated = truncate_output(str(raw_output), self.max_output_chars)
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=True,
                output=output,
                error=None,
                truncated=truncated,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
        except Exception as exc:
            err_msg, truncated = truncate_output(f"{type(exc).__name__}: {exc}", 1500)
            return ToolResult(
                tool_call_id=call.id,
                name=call.name,
                ok=False,
                output="",
                error=err_msg,
                truncated=truncated,
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
