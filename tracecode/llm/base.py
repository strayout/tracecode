from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from tracecode.models import TokenUsage, ToolCall


def is_prompt_too_long_error(exc: Exception) -> bool:
    """Detect context-overflow errors (HTTP 400/413 or provider keywords)."""
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    msg = str(exc).lower()
    keywords = (
        "context_length_exceeded",
        "prompt_too_long",
        "prompt is too long",
        "maximum context length",
        "too many tokens",
        "input is too long",
        "request too large",
    )
    if any(k in msg for k in keywords):
        return True
    if status == 413:
        return True
    return False


class LLMResponse(BaseModel):
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    raw_finish_reason: str = ""
    api_mode_used: str = ""
    raw_items: list[dict[str, Any]] = Field(default_factory=list)


class BaseLLMClient(ABC):
    model_name: str = "base"

    @abstractmethod
    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        """Generate next assistant turn given chat-style messages and OpenAI tool schemas."""

    def finish_text(self, messages: list[dict[str, Any]], *, limit: int) -> LLMResponse:
        """Tool-free final request. Backends with an output cap should enforce limit."""
        return self.generate(messages, [])

    def summarize(self, system_prompt: str, user_content: str) -> tuple[str, TokenUsage]:
        """Optional helper for L3/L4 context compaction summaries."""
        resp = self.generate(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            [],
        )
        return resp.text.strip(), resp.usage
