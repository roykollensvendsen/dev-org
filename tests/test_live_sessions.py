"""Which sessions a trace still shows as running, read line by line (issue #2688)."""

from __future__ import annotations

import ast
import json
from datetime import datetime
from pathlib import Path

from dev_org.agents import quality_python
from dev_org.core import live_sessions
from dev_org.loop_control import start as loop_start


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


def _imports(path: Path) -> set[str]:
    """Every module a Python file imports from, by its dotted name."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    plain = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return names | plain


def test_the_loop_reads_the_live_session_without_the_delivery_package() -> None:
    """Loop start and stop read the trace here, and never pull in the delivery runner (issue #4486)."""
    assert vars(loop_start)["live_engine_session_from_trace"] is live_sessions.live_engine_session_from_trace
    package = Path(loop_start.__file__).parent
    reached = set().union(*(_imports(path) for path in package.glob("*.py")))
    assert {name for name in reached if name.startswith("dev_org.core.delivery")} == set()
    delivery = Path(live_sessions.__file__).parent / "delivery"
    assert not (delivery / "live_session.py").exists()


def test_the_live_session_is_the_oldest_one_still_open(tmp_path: Path) -> None:
    """The trace reader names the oldest open session, and nothing when the trace is missing."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("\n".join([_line("session.started", "t-2", 2), _line("loop.picked", "t-1", 1)]) + "\n")
    session = live_sessions.live_engine_session_from_trace(trace)
    assert session is not None
    assert (session["task_id"], session["marker"]) == ("t-1", "loop.picked")
    assert live_sessions.live_engine_session_from_trace(tmp_path / "missing.jsonl") is None


def test_reading_open_sessions_stays_within_complexity_ten() -> None:
    """Each function is measured the way the quality report measures it."""
    tree = ast.parse(Path(live_sessions.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    measured = {node.name: quality_python.complexity(node) for node in functions}
    assert "open_sessions" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}
