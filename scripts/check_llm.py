"""Verify .env OpenAI relay connectivity with a real 2-turn tool-calling roundtrip."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tracecode.config import load_settings
from tracecode.llm.openai_client import OpenAIRelayClient


def main() -> int:
    settings = load_settings()
    if not settings.openai_api_key or settings.openai_api_key.startswith("sk-your-"):
        print("ERROR: Please copy .env.example to .env and fill OPENAI_BASE_URL and OPENAI_API_KEY.")
        return 1

    print(f"Testing relay: model={settings.model} api_mode={settings.api_mode}")
    client = OpenAIRelayClient(
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=settings.model,
        api_mode=settings.api_mode,
        timeout_sec=45.0,
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "ping_tool",
                "description": "Return pong for connectivity check.",
                "parameters": {
                    "type": "object",
                    "properties": {"msg": {"type": "string"}},
                    "required": ["msg"],
                },
            },
        }
    ]
    messages: list[dict] = [
        {"role": "system", "content": "You must call ping_tool with msg='hello' first, then after receiving its output reply with the exact tool output."},
        {"role": "user", "content": "Please run ping_tool now."},
    ]
    r1 = client.generate(messages=messages, tools=tools)
    print(f"Round 1 mode={r1.api_mode_used} finish={r1.raw_finish_reason} usage={r1.usage.model_dump()}")
    if not r1.tool_calls or r1.tool_calls[0].name != "ping_tool":
        print(f"FAIL: Round 1 did not call ping_tool. tool_calls={r1.tool_calls} text={r1.text!r}")
        return 2

    tc = r1.tool_calls[0]
    if tc.arguments.get("msg") != "hello":
        print(f"FAIL: Unexpected tool arguments: {tc.arguments}")
        return 3

    assistant_msg: dict = {
        "role": "assistant",
        "content": r1.text or None,
        "tool_calls": [
            {
                "id": tc.id,
                "type": "function",
                "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
            }
        ],
    }
    if r1.raw_items:
        assistant_msg["_responses_items"] = r1.raw_items
    messages.append(assistant_msg)
    messages.append({"role": "tool", "tool_call_id": tc.id, "content": "pong:hello"})

    r2 = client.generate(messages=messages, tools=tools)
    print(f"Round 2 mode={r2.api_mode_used} finish={r2.raw_finish_reason} usage={r2.usage.model_dump()} text={r2.text!r}")
    if not r2.text.strip():
        print("FAIL: Round 2 returned empty final text.")
        return 4
    print("CHECK_LLM_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
