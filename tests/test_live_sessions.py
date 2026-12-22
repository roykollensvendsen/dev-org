"""Which sessions a trace still shows as running, read line by line (issue #2688)."""

from __future__ import annotations

import ast
import json
from datetime import datetime
from pathlib import Path

from dev_org.agents import quality_python
from dev_org.core import live_sessions


def _line(event_type: str, task_id: str, minute: int) -> str:
    """One whole trace line, written at the given minute."""
    record = {
        "event_type": event_type,
        "task_id": task_id,
        "attempt_id": f"a-{task_id}",
        "occurred_at": f"2026-12-22T10:{minute:02d}:00+00:00",
    }
    return json.dumps(record)


def _open_tasks(lines: list[str]) -> list[object]:
    """The task ids of the open sessions, in the order they are reported."""
    live = live_sessions.open_sessions(
        lines,
        open_markers=frozenset({"session.started"}),
        close_markers=frozenset({"session.ended"}),
        epoch_of=lambda value: int(datetime.fromisoformat(str(value)).timestamp()),
    )
    return [marker["task_id"] for marker in live]


def test_a_half_written_line_does_not_hide_the_open_session() -> None:
    """A cut-off line is passed over, wherever it stands among the good lines."""
    cut_off = _line("session.ended", "t-1", 3)[:40]
    assert _open_tasks([_line("session.started", "t-1", 1), cut_off]) == ["t-1"]
    assert _open_tasks([cut_off, _line("session.started", "t-1", 1)]) == ["t-1"]


def test_a_bare_closing_record_closes_every_session_before_it() -> None:
    """Only sessions opened after a closing record without a task id stay open, oldest first."""
    before = [_line("session.started", "t-1", 1), _line("session.started", "t-2", 2)]
    bare_close = _line("session.ended", "", 3)
    after = [_line("session.started", "t-4", 5), _line("session.started", "t-3", 4)]
    assert _open_tasks(before) == ["t-1", "t-2"]
    assert _open_tasks([*before, bare_close]) == []
    assert _open_tasks([*before, bare_close, *after]) == ["t-3", "t-4"]


def test_reading_open_sessions_stays_within_complexity_ten() -> None:
    """Each function is measured the way the quality report measures it."""
    tree = ast.parse(Path(live_sessions.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    measured = {node.name: quality_python.complexity(node) for node in functions}
    assert "open_sessions" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}
