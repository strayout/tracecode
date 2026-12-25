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
    """Only fall back from /v1/chat/completions to /v1/responses on endpoint-mismatch errors."""
    if not isinstance(exc, APIStatusError):
        return False
    status = getattr(exc, "status_code", None)
    body_text = str(exc).lower()
    # Parameter rejection (e.g. temperature, tools schema) must NOT trigger endpoint switch.
    if any(p in body_text for p in ("temperature", "max_tokens", "tool_choice", "invalid parameter")):
        return False
    if status == 404:
        return True
    if status in (400, 405, 422):
        keywords = (
            "use /v1/responses",
            "responses api",
            "endpoint is not supported",
            "unsupported endpoint",
            "not supported on /v1/chat/completions",
            "only available in the responses",
            "unknown url",
            "method not allowed",
        )
        return any(k in body_text for k in keywords)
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
            raw_items = msg.get("_responses_items")
            if raw_items:
                # Preserve exact native output item order from prior Responses API turn.
                items.extend(raw_items)
            else:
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
            "max_retries": 0,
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
                resp = self._call_with_retry(self._call_responses, messages, tools)
                if self._detected_mode is None:
                    self._detected_mode = "responses"
                return resp
            resp = self._call_with_retry(self._call_chat, messages, tools)
            if self._detected_mode is None:
                self._detected_mode = "chat"
            return resp
        except Exception as exc:
            if (
                self._configured_mode == "auto"
                and self._detected_mode is None
                and mode == "chat"
                and _is_responses_fallback_error(exc)
            ):
                # Do NOT cache "responses" until the fallback call actually succeeds!
                resp = self._call_with_retry(self._call_responses, messages, tools)
                self._detected_mode = "responses"
                return resp
            raise

    def _call_with_retry(
        self,
        fn,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                return fn(messages, tools)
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
        # Strip private internal keys before sending to Chat Completions API.
        clean_messages = [
            {k: v for k, v in m.items() if not k.startswith("_")} for m in messages
        ]
        # Omit temperature so reasoning models (e.g. gpt-6.3-astra / o-series) never reject it.
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": clean_messages,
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
        p_tok = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        c_tok = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        raw_total = int(getattr(usage_obj, "total_tokens", 0) or 0)
        t_tok = raw_total if raw_total > 0 else (p_tok + c_tok)
        return LLMResponse(
            text=msg.content or "",
            tool_calls=parsed_calls,
            usage=TokenUsage(prompt_tokens=p_tok, completion_tokens=c_tok, total_tokens=t_tok),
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
        }
        if instructions:
            kwargs["instructions"] = instructions
        if tools:
            kwargs["tools"] = _chat_tools_to_responses_tools(tools)

        resp = self._client.responses.create(**kwargs)
        text_parts: list[str] = []
        parsed_calls: list[ToolCall] = []
        raw_items: list[dict[str, Any]] = []
        for item in getattr(resp, "output", None) or []:
            item_type = getattr(item, "type", None)
            if item_type == "message":
                content_texts: list[str] = []
                for c in getattr(item, "content", None) or []:
                    if getattr(c, "type", None) in ("output_text", "text"):
                        txt = getattr(c, "text", "")
                        if txt:
                            text_parts.append(txt)
                            content_texts.append(txt)
                if content_texts:
                    raw_items.append({"role": "assistant", "content": "\n".join(content_texts)})
            elif item_type == "function_call":
                call_id = getattr(item, "call_id", None) or getattr(item, "id", "call_unknown")
                fn_name = getattr(item, "name", "")
                fn_args = getattr(item, "arguments", "{}")
                if not isinstance(fn_args, str):
                    fn_args = json.dumps(fn_args, ensure_ascii=False)
                raw_items.append(
                    {
                        "type": "function_call",
                        "call_id": call_id,
                        "name": fn_name,
                        "arguments": fn_args,
                    }
                )
                parsed_calls.append(
                    ToolCall(
                        id=call_id,
                        name=fn_name,
                        arguments=_safe_parse_args(fn_args),
                    )
                )
        if not text_parts:
            fallback_text = getattr(resp, "output_text", "") or ""
            if fallback_text:
                text_parts.append(fallback_text)
                raw_items.insert(0, {"role": "assistant", "content": fallback_text})

        usage_obj = getattr(resp, "usage", None)
        p_tok = int(getattr(usage_obj, "input_tokens", 0) or 0)
        c_tok = int(getattr(usage_obj, "output_tokens", 0) or 0)
        raw_total = int(getattr(usage_obj, "total_tokens", 0) or 0)
        t_tok = raw_total if raw_total > 0 else (p_tok + c_tok)
        return LLMResponse(
            text="\n".join(text_parts),
            tool_calls=parsed_calls,
            usage=TokenUsage(prompt_tokens=p_tok, completion_tokens=c_tok, total_tokens=t_tok),
            raw_finish_reason=str(getattr(resp, "status", "") or ""),
            api_mode_used="responses",
            raw_items=raw_items,
        )
