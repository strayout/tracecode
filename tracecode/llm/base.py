from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field

from tracecode.models import TokenUsage, ToolCall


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
    ) -> LLMResponse:
        """Generate next assistant turn given chat-style messages and OpenAI tool schemas."""
