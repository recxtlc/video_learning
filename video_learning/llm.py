"""Calling Claude: one helper used by every command, the web app and the AWS worker.

Results come back through structured outputs (output_config.format), so the reply is
always JSON matching the schema. (Forcing a tool call with tool_choice, as v0.1 did,
is rejected with a 400 by Claude Sonnet 5.5 and Claude Opus 5.5.)

Two backends:
  - the Claude API: ANTHROPIC_API_KEY (or `ant auth login`), model e.g. claude-sonnet-5-5
  - Claude in Amazon Bedrock: set VIDEO_LEARNING_LLM=bedrock and AWS_REGION, model
    e.g. anthropic.claude-sonnet-5-5. Uses the AWS credentials of the machine or Lambda.
"""
from __future__ import annotations

import copy
import json
import os
import sys

DEFAULT_MODEL = os.environ.get("VIDEO_STUDY_MODEL", "claude-sonnet-5-5")

# JSON Schema keywords structured outputs may not accept; the code validates these itself.
_DROP = {"minItems", "maxItems", "minimum", "maximum", "minLength", "maxLength"}


def backend() -> str:
    return os.environ.get("VIDEO_LEARNING_LLM", "anthropic").lower()


def get_client():
    """A client for the configured backend. Exits with help text if it can't be built."""
    if backend() == "bedrock":
        from anthropic import AnthropicBedrockMantle

        region = os.environ.get("BEDROCK_REGION") or os.environ.get("AWS_REGION")
        return AnthropicBedrockMantle(aws_region=region, max_retries=4)
    import anthropic

    try:  # credentials: ANTHROPIC_API_KEY, or a profile from `ant auth login`
        return anthropic.Anthropic(max_retries=4)
    except Exception as e:  # no credentials found
        sys.exit(
            f"No Anthropic credentials found ({e}).\n"
            "Sign in with:  ant auth login   (or set ANTHROPIC_API_KEY)\n"
            "then open a new terminal."
        )


def strict_schema(schema: dict) -> dict:
    """Make a schema fit structured outputs: every object closed and fully required."""
    s = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            for k in list(node):
                if k in _DROP:
                    del node[k]
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(s)
    return s


def call_tool(client, model: str, system: str, prompt: str, tool: dict, max_tokens: int = 16000) -> tuple[dict, object]:
    """Ask Claude for a JSON object matching tool["input_schema"]; return (object, usage).

    `tool` keeps the {name, description, input_schema} shape the commands already use."""
    msg = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=f"{system}\n\nReply only with the JSON object ({tool['name']}): {tool['description']}",
        messages=[{"role": "user", "content": prompt}],
        output_config={"format": {"type": "json_schema", "schema": strict_schema(tool["input_schema"])}},
    )
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude declined this request")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off (max_tokens); try a smaller unit or fewer items")
    text = next((b.text for b in msg.content if b.type == "text"), None)
    if text is None:
        raise RuntimeError("Claude returned no result")
    return json.loads(text), msg.usage
