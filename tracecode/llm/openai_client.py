from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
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


def _extract_cached_tokens(usage_obj: Any, attr_name: str = "prompt_tokens_details", prompt_tokens: int = 0) -> int:
    details = getattr(usage_obj, attr_name, None)
    if details is None:
        return 0
    raw = int(getattr(details, "cached_tokens", 0) or 0)
    if prompt_tokens > 0:
        return min(max(raw, 0), prompt_tokens)
    return max(raw, 0)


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
    """OpenAI-compatible relay client supporting Chat Completions (stream/sync) and Responses API."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str = "gpt-6.3-astra",
        api_mode: Literal["auto", "chat", "responses"] = "auto",
        timeout_sec: float = 90.0,
        max_retries: int = 2,
        output_limit: int | None = None,
        restrict_redirects: bool = False,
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
        if restrict_redirects:
            local = urlsplit(base_url).hostname in {"127.0.0.1", "::1", "localhost"}
            client_kwargs["http_client"] = httpx.Client(follow_redirects=False, timeout=timeout_sec, trust_env=not local)
        self._client = OpenAI(**client_kwargs)
        self._output_limit = output_limit
        self.model_name = model
        self._configured_mode = api_mode
        self._detected_mode: Literal["chat", "responses"] | None = (
            None if api_mode == "auto" else api_mode
        )
        self._max_retries = max_retries
        self._stream_supported = True

    def close(self) -> None:
        self._client.close()

    @property
    def active_mode(self) -> str:
        return self._detected_mode or self._configured_mode

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        on_text_delta: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        mode = self._detected_mode or "chat"
        try:
            if mode == "responses":
                resp = self._call_with_retry(self._call_responses, messages, tools, on_text_delta)
                if self._detected_mode is None:
                    self._detected_mode = "responses"
                return resp
            resp = self._call_with_retry(self._call_chat, messages, tools, on_text_delta)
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
                resp = self._call_with_retry(self._call_responses, messages, tools, on_text_delta)
                self._detected_mode = "responses"
                return resp
            raise

    def finish_text(self, messages: list[dict[str, Any]], *, limit: int) -> LLMResponse:
        # Per-call view shares the transport without changing concurrent requests.
        from copy import copy

        client = copy(self)
        client._output_limit = min(self._output_limit or limit, limit)
        return client.generate(messages, [])

    def summarize(self, system_prompt: str, user_content: str) -> tuple[str, TokenUsage]:
        resp = self.generate(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            [],
        )
        return resp.text.strip(), resp.usage

    def _call_with_retry(
        self,
        fn,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text_delta: Callable[[str], None] | None,
    ) -> LLMResponse:
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                if on_text_delta is None:
                    return fn(messages, tools)
                return fn(messages, tools, on_text_delta)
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
        on_text_delta: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        clean_messages = [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages]
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": clean_messages,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if self._output_limit:
            kwargs["max_completion_tokens"] = self._output_limit

        if on_text_delta is not None and self._stream_supported:
            try:
                return self._call_chat_stream(kwargs, on_text_delta)
            except APIStatusError as exc:
                if getattr(exc, "status_code", 0) in (400, 404, 422, 501):
                    # Relay likely rejects stream_options; degrade cleanly to non-streaming.
                    self._stream_supported = False
                else:
                    raise
            except (KeyError, AttributeError, TypeError, ValueError):
                self._stream_supported = False

        try:
            resp = self._client.chat.completions.create(**kwargs)
        except APIStatusError as exc:
            # Some compatible servers only recognize the older output limit.
            if not self._output_limit or exc.status_code not in (400, 422) or "max_completion_tokens" not in str(exc):
                raise
            kwargs["max_tokens"] = kwargs.pop("max_completion_tokens")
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
        cached = _extract_cached_tokens(usage_obj, "prompt_tokens_details", p_tok)
        text = msg.content or ""
        if on_text_delta is not None and text:
            try:
                on_text_delta(text)
            except Exception:
                pass
        return LLMResponse(
            text=text,
            tool_calls=parsed_calls,
            usage=TokenUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                cached_prompt_tokens=cached,
            ),
            raw_finish_reason=str(getattr(choice, "finish_reason", "") or ""),
            api_mode_used="chat",
        )

    def _call_chat_stream(
        self,
        base_kwargs: dict[str, Any],
        on_text_delta: Callable[[str], None],
    ) -> LLMResponse:
        kwargs = {
            **base_kwargs,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        stream = self._client.chat.completions.create(**kwargs)
        text_parts: list[str] = []
        tool_calls_map: dict[int, dict[str, str]] = {}
        finish_reason = ""
        p_tok = 0
        c_tok = 0
        t_tok = 0
        cached = 0

        for chunk in stream:
            usage_obj = getattr(chunk, "usage", None)
            if usage_obj is not None:
                p_tok = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
                c_tok = int(getattr(usage_obj, "completion_tokens", 0) or 0)
                raw_total = int(getattr(usage_obj, "total_tokens", 0) or 0)
                t_tok = raw_total if raw_total > 0 else (p_tok + c_tok)
                cached = _extract_cached_tokens(usage_obj, "prompt_tokens_details", p_tok)

            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            ch = choices[0]
            if getattr(ch, "finish_reason", None):
                finish_reason = str(ch.finish_reason)
            delta = getattr(ch, "delta", None)
            if delta is None:
                continue
            content_delta = getattr(delta, "content", None)
            if content_delta:
                text_parts.append(content_delta)
                try:
                    on_text_delta(content_delta)
                except Exception:
                    pass
            for tc in getattr(delta, "tool_calls", None) or []:
                idx = int(getattr(tc, "index", 0) or 0)
                entry = tool_calls_map.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if getattr(tc, "id", None):
                    entry["id"] = str(tc.id)
                fn = getattr(tc, "function", None)
                if fn is not None:
                    if getattr(fn, "name", None):
                        entry["name"] += str(fn.name)
                    if getattr(fn, "arguments", None):
                        entry["arguments"] += str(fn.arguments)

        parsed_calls = [
            ToolCall(
                id=entry["id"] or f"call_{idx}",
                name=entry["name"],
                arguments=_safe_parse_args(entry["arguments"]),
            )
            for idx, entry in sorted(tool_calls_map.items())
            if entry["name"]
        ]
        if t_tok == 0:
            t_tok = p_tok + c_tok
        return LLMResponse(
            text="".join(text_parts),
            tool_calls=parsed_calls,
            usage=TokenUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                cached_prompt_tokens=cached,
            ),
            raw_finish_reason=finish_reason,
            api_mode_used="chat_stream",
        )

    def _call_responses(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text_delta: Callable[[str], None] | None = None,
    ) -> LLMResponse:
        instructions, input_items = _chat_messages_to_responses_input(messages)
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "input": input_items,
        }
        if instructions:
            kwargs["instructions"] = instructions
        if self._output_limit:
            kwargs["max_output_tokens"] = self._output_limit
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

        text = "\n".join(text_parts)
        if on_text_delta is not None and text:
            try:
                on_text_delta(text)
            except Exception:
                pass

        usage_obj = getattr(resp, "usage", None)
        p_tok = int(getattr(usage_obj, "input_tokens", 0) or 0)
        c_tok = int(getattr(usage_obj, "output_tokens", 0) or 0)
        raw_total = int(getattr(usage_obj, "total_tokens", 0) or 0)
        t_tok = raw_total if raw_total > 0 else (p_tok + c_tok)
        cached = _extract_cached_tokens(usage_obj, "input_tokens_details", p_tok)
        return LLMResponse(
            text=text,
            tool_calls=parsed_calls,
            usage=TokenUsage(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=t_tok,
                cached_prompt_tokens=cached,
            ),
            raw_finish_reason=str(getattr(resp, "status", "") or ""),
            api_mode_used="responses",
            raw_items=raw_items,
        )
