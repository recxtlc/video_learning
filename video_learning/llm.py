"""Small helpers shared by the commands that call Claude."""
from __future__ import annotations

import os
import sys

DEFAULT_MODEL = os.environ.get("VIDEO_STUDY_MODEL", "claude-sonnet-5-5")


def get_client():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit(
            "ANTHROPIC_API_KEY is not set.\n"
            "Create a key at https://console.anthropic.com/ then run:\n"
            '  setx ANTHROPIC_API_KEY "sk-ant-..."\n'
            "and open a new terminal."
        )
    import anthropic

    return anthropic.Anthropic(max_retries=4)


def call_tool(client, model: str, system: str, prompt: str, tool: dict, max_tokens: int = 8000) -> tuple[dict, object]:
    """Ask Claude to answer by calling `tool`; return (tool input, usage)."""
    msg = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        tools=[tool],
        tool_choice={"type": "tool", "name": tool["name"]},
        messages=[{"role": "user", "content": prompt}],
    )
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off (max_tokens)")
    block = next((b for b in msg.content if b.type == "tool_use"), None)
    if block is None:
        raise RuntimeError("Claude did not return a result")
    return block.input, msg.usage
