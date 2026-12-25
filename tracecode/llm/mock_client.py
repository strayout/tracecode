from __future__ import annotations

from collections.abc import Callable
from typing import Any

from tracecode.llm.base import BaseLLMClient, LLMResponse

PolicyFn = Callable[[list[dict[str, Any]], list[dict[str, Any]], int], LLMResponse]


class MockLLMClient(BaseLLMClient):
    """Deterministic offline LLM client for tests and zero-cost demos."""

    def __init__(
        self,
        responses: list[LLMResponse] | None = None,
        policy: PolicyFn | None = None,
        model_name: str = "mock-llm",
    ) -> None:
        if responses is None and policy is None:
            raise ValueError("Provide either responses or policy to MockLLMClient.")
        self._responses = list(responses) if responses is not None else None
        self._policy = policy
        self._call_count = 0
        self.model_name = model_name
        self.recorded_calls: list[list[dict[str, Any]]] = []

    @property
    def call_count(self) -> int:
        return self._call_count

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        idx = self._call_count
        self._call_count += 1
        # Shallow snapshot of message dicts for assertions
        self.recorded_calls.append([dict(m) for m in messages])
        if self._policy is not None:
            return self._policy(messages, tools, idx)
        assert self._responses is not None
        if idx < len(self._responses):
            return self._responses[idx]
        return LLMResponse(text="MockLLM exhausted scripted responses.", tool_calls=[])
