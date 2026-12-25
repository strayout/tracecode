from __future__ import annotations

import json
import time
from typing import Any, Literal

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from tracecode.llm.base import BaseLLMClient, LLMResponse
from tracecode.models import TokenUsage, ToolCall


def _safe_parse_args(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    text = raw.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"_raw": parsed}
    except json.JSONDecodeError:
        return {"_json_error": text}


def _is_responses_fallback_error(exc: Exception) -> bool:
    if not isinstance(exc, APIStatusError):
        return False
    status = getattr(exc, "status_code", None)
    body_text = str(exc).lower()
    if status in (400, 404, 405, 422):
        keywords = (
            "responses",
            "chat/completions",
            "not supported",
            "unsupported endpoint",
            "unknown url",
            "not found",
            "use /v1/responses",
            "only available in",
        )
        return any(k in body_text for k in keywords) or status == 404
    return False


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, (APITimeoutError, APIConnectionError)):
        return True
    if isinstance(exc, APIStatusError):
        return getattr(exc, "status_code", 0) in (408, 429, 500, 502, 503, 504)
    return False


def _chat_tools_to_responses_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for tool in tools:
        if tool.get("type") == "function" and "function" in tool:
            fn = tool["function"]
            converted.append(
                {
                    "type": "function",
                    "name": fn["name"],
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
                }
            )
        else:
            converted.append(tool)
    return converted


def _chat_messages_to_responses_input(
    messages: list[dict[str, Any]],
) -> tuple[str | None, list[dict[str, Any]]]:
    instructions_parts: list[str] = []
    items: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role == "system":
            if content:
                instructions_parts.append(str(content))
        elif role == "user":
            items.append({"role": "user", "content": str(content or "")})
        elif role == "assistant":
            if content:
                items.append({"role": "assistant", "content": str(content)})
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {})
                items.append(
                    {
                        "type": "function_call",
                        "call_id": tc.get("id", "call_unknown"),
                        "name": fn.get("name", ""),
                        "arguments": fn.get("arguments", "{}"),
                    }
                )
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.get("tool_call_id", "call_unknown"),
                    "output": str(content or ""),
                }
            )
    instructions = "\n\n".join(instructions_parts) if instructions_parts else None
    return instructions, items


class OpenAIRelayClient(BaseLLMClient):
    """OpenAI-compatible relay client supporting both Chat Completions and Responses API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "gpt-6.3-astra",
        api_mode: Literal["auto", "chat", "responses"] = "auto",
        timeout_sec: float = 90.0,
        max_retries: int = 2,
    ) -> None:
        if not api_key:
            raise ValueError("OPENAI_API_KEY is required for OpenAIRelayClient.")
        client_kwargs: dict[str, Any] = {
            "api_key": api_key,
            "timeout": timeout_sec,
            "max_retries": 0,  # Managed explicitly below for predictable backoff.
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = OpenAI(**client_kwargs)
        self.model_name = model
        self._configured_mode = api_mode
        self._detected_mode: Literal["chat", "responses"] | None = (
            None if api_mode == "auto" else api_mode
        )
        self._max_retries = max_retries

    @property
    def active_mode(self) -> str:
        return self._detected_mode or self._configured_mode

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        mode = self._detected_mode or "chat"
        try:
            if mode == "responses":
                return self._call_with_retry(self._call_responses, messages, tools)
            return self._call_with_retry(self._call_chat, messages, tools)
        except Exception as exc:
            if (
                self._configured_mode == "auto"
                and self._detected_mode is None
                and mode == "chat"
                and _is_responses_fallback_error(exc)
            ):
                self._detected_mode = "responses"
                return self._call_with_retry(self._call_responses, messages, tools)
            raise

    def _call_with_retry(self, fn, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                resp = fn(messages, tools)
                if self._detected_mode is None:
                    self._detected_mode = "chat" if fn == self._call_chat else "responses"
                return resp
            except Exception as exc:
                last_exc = exc
                if attempt < self._max_retries and _is_transient_error(exc):
                    time.sleep(1.5 * (2**attempt))
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _call_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        resp = self._client.chat.completions.create(**kwargs)
        choice = resp.choices[0]
        msg = choice.message
        parsed_calls: list[ToolCall] = []
        for tc in getattr(msg, "tool_calls", None) or []:
            fn = tc.function
            parsed_calls.append(
                ToolCall(
                    id=tc.id,
                    name=fn.name,
                    arguments=_safe_parse_args(fn.arguments),
                )
            )
        usage_obj = getattr(resp, "usage", None)
        usage = TokenUsage(
            prompt_tokens=int(getattr(usage_obj, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage_obj, "completion_tokens", 0) or 0),
            total_tokens=int(getattr(usage_obj, "total_tokens", 0) or 0),
        )
        return LLMResponse(
            text=msg.content or "",
            tool_calls=parsed_calls,
            usage=usage,
            raw_finish_reason=str(getattr(choice, "finish_reason", "") or ""),
            api_mode_used="chat",
        )

    def _call_responses(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        instructions, input_items = _chat_messages_to_responses_input(messages)
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "input": input_items,
            "temperature": 0,
        }
        if instructions:
            kwargs["instructions"] = instructions
        if tools:
            kwargs["tools"] = _chat_tools_to_responses_tools(tools)

        resp = self._client.responses.create(**kwargs)
        text_parts: list[str] = []
        parsed_calls: list[ToolCall] = []
        for item in getattr(resp, "output", None) or []:
            item_type = getattr(item, "type", None)
            if item_type == "message":
                for c in getattr(item, "content", None) or []:
                    if getattr(c, "type", None) in ("output_text", "text"):
                        txt = getattr(c, "text", "")
                        if txt:
                            text_parts.append(txt)
            elif item_type == "function_call":
                parsed_calls.append(
                    ToolCall(
                        id=getattr(item, "call_id", None) or getattr(item, "id", "call_unknown"),
                        name=getattr(item, "name", ""),
                        arguments=_safe_parse_args(getattr(item, "arguments", "{}")),
                    )
                )
        if not text_parts:
            fallback_text = getattr(resp, "output_text", "") or ""
            if fallback_text:
                text_parts.append(fallback_text)

        usage_obj = getattr(resp, "usage", None)
        p_tok = int(getattr(usage_obj, "input_tokens", 0) or 0)
        c_tok = int(getattr(usage_obj, "output_tokens", 0) or 0)
        t_tok = int(getattr(usage_obj, "total_tokens", 0) or (p_tok + c_tok))
        return LLMResponse(
            text="\n".join(text_parts),
            tool_calls=parsed_calls,
            usage=TokenUsage(prompt_tokens=p_tok, completion_tokens=c_tok, total_tokens=t_tok),
            raw_finish_reason=str(getattr(resp, "status", "") or ""),
            api_mode_used="responses",
        )
