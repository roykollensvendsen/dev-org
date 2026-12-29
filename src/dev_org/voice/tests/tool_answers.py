"""Read the answer a voice tool gave over MCP, as the tests compare it (issue #5784)."""

from __future__ import annotations

import json
from typing import Any

from mcp.types import CallToolResult, TextContent

from dev_org.voice.say import SIMULATED_PREFIX


def answer_of(result: CallToolResult) -> dict[str, Any]:
    """The tool's answer: its structured fields, or the JSON of its first text."""
    if isinstance(result.structured_content, dict):
        return result.structured_content
    first = result.content[0]
    assert isinstance(first, TextContent), first
    answer: dict[str, Any] = json.loads(first.text)
    return answer


def say_of(answer: dict[str, Any]) -> str:
    """The ``say`` without its simulate prefix, as the page shows it."""
    say: str = answer["say"]
    return say.removeprefix(SIMULATED_PREFIX)
