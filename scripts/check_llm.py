"""Verify .env OpenAI relay connectivity and tool-calling compatibility."""

from __future__ import annotations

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
    resp = client.generate(
        messages=[
            {"role": "system", "content": "Call ping_tool with msg='hello'."},
            {"role": "user", "content": "Please call ping_tool now."},
        ],
        tools=tools,
    )
    print(f"API mode used: {resp.api_mode_used}")
    print(f"Tokens: {resp.usage.model_dump()}")
    print(f"Tool calls: {[tc.model_dump() for tc in resp.tool_calls]}")
    if resp.text:
        print(f"Text: {resp.text[:200]}")
    print("CHECK_LLM_OK" if resp.tool_calls or resp.text else "CHECK_LLM_EMPTY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
