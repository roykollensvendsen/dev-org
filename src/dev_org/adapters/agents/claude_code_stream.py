"""Reading a Claude Code transcript into dev-org's normalized events (issue #2375).

The Claude Code adapter follows a run by reading the conversation's own
transcript from Claude Code's session store. This module turns those
recorded messages into delivery steps: a prompt the session was given, a
text the model wrote, a tool it called, and one closing count of how many
calls ran the whole test suite (issue #959). It reads messages only; it
never starts or talks to the engine.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.adapters.agents.test_scope import is_whole_suite_run
from dev_org.foundation.state.models import Event

if TYPE_CHECKING:
    from collections.abc import Sequence

    from claude_agent_sdk import SessionMessage

    from dev_org.foundation.state.models import Attempt


def transcript_events(attempt: Attempt, messages: Sequence[SessionMessage]) -> list[Event]:
    """The steps a recorded transcript holds, closed by its whole-suite count."""
    events = [event for message in messages for event in _message_events(attempt, message)]
    if not messages:
        return events
    # The count a review reads to see whether the test-scope rule held (issue #959).
    whole_suite_runs = sum(1 for event in events if event.payload.get("whole_suite_run"))
    events.append(_event("task.progress", attempt, {"whole_suite_runs": whole_suite_runs}))
    return events


def _message_events(attempt: Attempt, message: SessionMessage) -> list[Event]:
    """The steps one recorded message holds: a prompt, or the model's blocks."""
    content = message.message.get("content")
    if message.type == "user":
        text = _prompt_text(content)
        return [_event("task.progress", attempt, {"prompt": text, "agent_reported": True})] if text else []
    if message.type == "assistant" and isinstance(content, list):
        return [event for block in content if (event := _block_event(attempt, block)) is not None]
    return []


def _block_event(attempt: Attempt, block: dict[str, object]) -> Event | None:
    """One block of the model's answer as a step: a tool call or a written text."""
    if block.get("type") == "tool_use":
        return _tool_event(attempt, block)
    text = block.get("text")
    if block.get("type") == "text" and text:
        return _event("task.progress", attempt, {"text": text, "agent_reported": True})
    return None


def _prompt_text(content: object) -> str:
    """A prompt's words: the string itself, or its text blocks joined."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(t for t in texts if t.strip())


def _tool_event(attempt: Attempt, block: dict[str, object]) -> Event:
    """One tool call as a ``task.tool`` event, marked when it ran the whole suite (issue #959)."""
    payload: dict[str, object] = {"name": block.get("name"), "input": _brief(block.get("input"))}
    if _runs_whole_suite(block):
        payload["whole_suite_run"] = True
    return _event("task.tool", attempt, payload)


def _runs_whole_suite(block: dict[str, object]) -> bool:
    """Whether a tool call is a shell command that ran the whole suite (issue #959)."""
    tool_input = block.get("input")
    if block.get("name") != "Bash" or not isinstance(tool_input, dict):
        return False
    command = tool_input.get("command")
    return isinstance(command, str) and is_whole_suite_run(command)


def _brief(value: object, max_chars: int = 300) -> object:
    """Shrink a tool input (a whole file for Write, say) to a loggable size."""
    if isinstance(value, dict):
        return {k: _brief(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_brief(v) for v in value[:20]]
    if isinstance(value, str) and len(value) > max_chars:
        return value[:max_chars] + "..."
    return value


def _event(event_type: str, attempt: Attempt, payload: dict[str, object]) -> Event:
    """Build one normalized event tied to the attempt (event schema v1)."""
    return Event(
        id=f"ev-{uuid.uuid4().hex[:12]}",
        event_type=event_type,
        organization_id="",
        project_id="",
        task_id=attempt.task_id,
        attempt_id=attempt.id,
        source="claude-code",
        occurred_at=datetime.now(UTC),
        recorded_at=datetime.now(UTC),
        payload=payload,
    )


__all__ = ["transcript_events"]
