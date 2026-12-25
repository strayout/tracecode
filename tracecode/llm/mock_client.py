from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tracecode.llm.base import BaseLLMClient, LLMResponse
from tracecode.models import TokenUsage

PolicyFn = Callable[[list[dict[str, Any]], list[dict[str, Any]], int], LLMResponse]


class MockLLMClient(BaseLLMClient):
    """Deterministic offline LLM client for tests and zero-cost demos."""

    def __init__(
        self,
        responses: list[LLMResponse] | None = None,
        policy: PolicyFn | None = None,
        model_name: str = "mock-llm",
        summary_text: str | None = None,
    ) -> None:
        if responses is None and policy is None:
            raise ValueError("Provide either responses or policy to MockLLMClient.")
        self._responses = list(responses) if responses is not None else None
        self._policy = policy
        self._call_count = 0
        self.model_name = model_name
        self.summary_text = summary_text
        self.recorded_calls: list[list[dict[str, Any]]] = []
        self.summarize_calls: int = 0

    @property
    def call_count(self) -> int:
        return self._call_count

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        idx = self._call_count
        self._call_count += 1
        self.recorded_calls.append([dict(m) for m in messages])
        if self._policy is not None:
            resp = self._policy(messages, tools, idx)
        else:
            assert self._responses is not None
            if idx < len(self._responses):
                resp = self._responses[idx]
            else:
                resp = LLMResponse(text="MockLLM exhausted scripted responses.", tool_calls=[])
        if on_text_delta is not None and resp.text:
            try:
                on_text_delta(resp.text)
            except Exception:
                pass
        return resp

    def summarize(self, system_prompt: str, user_content: str) -> tuple[str, TokenUsage]:
        self.summarize_calls += 1
        if self.summary_text is not None:
            return self.summary_text, TokenUsage(prompt_tokens=40, completion_tokens=20, total_tokens=60)
        head = user_content[:260].replace("\n", " ")
        return (
            f"Summary of earlier steps ({len(user_content)} chars archived). Context snippet: {head}",
            TokenUsage(prompt_tokens=40, completion_tokens=24, total_tokens=64),
        )
