"""Following a recorded Claude Code session gives the same steps and ending (issue #2375).

The test feeds ``follow_run`` a recorded transcript with a prompt, a tool
step, a usage line, a failed tool result, and a normal end, and pins the
events it reports, so splitting the reader into named steps keeps behaviour.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.adapters.agents import claude_code
from dev_org.adapters.agents.claude_code import CLAUDE_CODE_VERSION, ClaudeCodeAdapter
from dev_org.foundation.state.models import Attempt

if TYPE_CHECKING:
    import pytest

_Steps = list[tuple[str, dict[str, object]]]

_RECORDED = [
    SimpleNamespace(type="user", message={"content": "Start task t-1"}),
    SimpleNamespace(
        type="assistant",
        message={
            "content": [
                {"type": "text", "text": "Reading the code."},
                {"type": "tool_use", "name": "Bash", "input": {"command": "uv run pytest"}},
                {"type": "tool_use", "name": "Read", "input": {"file_path": "a.py"}},
                {"type": "text", "text": ""},
            ],
            "usage": {"input_tokens": 12, "output_tokens": 34},
        },
    ),
    SimpleNamespace(
        type="user",
        message={"content": [{"type": "tool_result", "is_error": True, "content": "boom"}]},
    ),
    SimpleNamespace(type="assistant", message={"content": "not a list"}),
    SimpleNamespace(type="system", message={"content": [{"type": "text", "text": "ignored"}]}),
    SimpleNamespace(
        type="user",
        message={"content": [{"type": "text", "text": "Go on"}, {"type": "text", "text": "  "}]},
    ),
    SimpleNamespace(type="assistant", message={"content": [{"type": "text", "text": "Done."}]}),
]


def _follow(monkeypatch: pytest.MonkeyPatch, messages: list[SimpleNamespace]) -> _Steps:
    monkeypatch.setattr(claude_code, "get_session_messages", lambda _sid, **_kw: messages)
    attempt = Attempt(id="a-1", task_id="t-1", engine_session_id="00000000-0000-0000-0000-000000000001")
    events = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION).follow_run(attempt)
    assert all(e.task_id == "t-1" and e.attempt_id == "a-1" and e.source == "claude-code" for e in events)
    return [(e.event_type, e.payload) for e in events]


def test_follow_run_reports_the_recorded_steps_and_ending(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _follow(monkeypatch, _RECORDED) == [
        ("task.progress", {"prompt": "Start task t-1", "agent_reported": True}),
        ("task.progress", {"text": "Reading the code.", "agent_reported": True}),
        ("task.tool", {"name": "Bash", "input": {"command": "uv run pytest"}, "whole_suite_run": True}),
        ("task.tool", {"name": "Read", "input": {"file_path": "a.py"}}),
        ("task.progress", {"prompt": "Go on", "agent_reported": True}),
        ("task.progress", {"text": "Done.", "agent_reported": True}),
        ("task.progress", {"whole_suite_runs": 1}),
    ]


def test_follow_run_shortens_a_long_tool_input_and_skips_a_targeted_test_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    targeted = {"type": "tool_use", "name": "Bash", "input": {"command": "uv run pytest tests/test_a.py"}}
    write = {"type": "tool_use", "name": "Write", "input": {"file_path": "a.py", "content": "x" * 400}}
    recorded = [SimpleNamespace(type="assistant", message={"content": [targeted, write]})]
    assert _follow(monkeypatch, recorded) == [
        ("task.tool", {"name": "Bash", "input": {"command": "uv run pytest tests/test_a.py"}}),
        ("task.tool", {"name": "Write", "input": {"file_path": "a.py", "content": "x" * 300 + "..."}}),
        ("task.progress", {"whole_suite_runs": 0}),
    ]


def test_follow_run_reports_nothing_for_an_empty_transcript(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _follow(monkeypatch, []) == []


def test_follow_run_reports_nothing_without_a_session() -> None:
    adapter = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION)
    assert adapter.follow_run(Attempt(id="a-1", task_id="t-1")) == []
