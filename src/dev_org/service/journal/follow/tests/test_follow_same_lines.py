"""``dev-org follow`` prints the same lines on a recorded trace (issue #3229).

The follow module now reads the durable log through the event contract alone,
and the trace through the issue, attempt and event contracts. This test plays
one recorded trace through both ways ``follow`` prints, and compares every line
with the lines it printed before the change.
"""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state.trace_event import event_from_trace
from dev_org.foundation.state.trace_records.trace import read_trace_records
from dev_org.service.journal.follow import watch as follow_watch

if TYPE_CHECKING:
    from collections.abc import Iterator

    from dev_org.foundation.state.models import Event

#: One delivery picked, worked on twice, and merged, as the loop records it.
_RECORDED: list[dict[str, object]] = [
    {
        "event_type": "loop.picked",
        "task_id": "t-GH-7",
        "attempt_id": "a-1",
        "title": "Fix the title",
        "occurred_at": "2026-12-20T10:00:00+00:00",
        "payload": {"external_id": 7, "title": "Fix the title"},
    },
    {
        "event_type": "task.progress",
        "task_id": "t-GH-7",
        "attempt_id": "a-1",
        "occurred_at": "2026-12-20T10:01:00+00:00",
        "payload": {"files": ["src/a.py"], "agent_reported": True},
    },
    {
        "event_type": "task.progress",
        "task_id": "t-GH-7",
        "attempt_id": "a-1",
        "occurred_at": "2026-12-20T10:02:00+00:00",
        "payload": {"files": ["src/a.py"], "agent_reported": True},
    },
    {
        "event_type": "loop.merged",
        "task_id": "t-GH-7",
        "attempt_id": "a-1",
        "occurred_at": "2026-12-20T10:05:00+00:00",
        "payload": {"pr": 9},
    },
]

#: What the trace fallback printed before the change.
_RECOVERY_LINES = [
    (
        "dev-org follow: the durable event log is empty or behind the trace; "
        "showing the recovery trace in the interim."
    ),
    "  partial  t-GH-7: touched src/a.py",
]

#: What the durable log printed before the change.
_DURABLE_LINES = [
    "dev-org follow: 4 event(s) in the organisation log (3 distinct step(s))",
    "10:00:00 loop.picked task=t-GH-7 attempt=a-1 lane=- engine=acp model=- node=-",
    "10:01:00 task.progress task=t-GH-7 attempt=a-1 lane=- engine=acp model=- node=-",
    "  touched src/a.py x2",
    "10:05:00 loop.merged task=t-GH-7 attempt=a-1 lane=- engine=acp model=- node=-",
]


class _OnlyEvents:
    """The durable log's event reads ``follow`` calls, and no other kind of record."""

    def __init__(self, events: list[Event]) -> None:
        """Hold the events in the order they were appended."""
        self.events = events

    def all_events(self) -> list[Event]:
        """Every event, oldest first."""
        return list(self.events)

    def latest_seq(self) -> int:
        """The sequence number of the newest event."""
        return len(self.events)

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """At most ``limit`` events after ``after_seq``."""
        return self.events[after_seq : after_seq + limit]


class _Connection:
    """A stand-in database connection that only remembers being closed."""

    def close(self) -> None:
        """Nothing to close."""


def _recorded(tmp_path: Path) -> Path:
    """The recorded trace written to a file, one JSON record per line."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in _RECORDED), encoding="utf-8")
    return trace


def _printed(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The lines printed since the last read, with the clock time of the read left out."""
    return [line.split(", read ")[0] for line in capsys.readouterr().out.splitlines()]


@pytest.fixture
def _utc_clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Print clock times in UTC for the test, and the machine's own zone after it."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("_utc_clock")
def test_follow_prints_the_same_lines_on_a_recorded_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both the trace fallback and the durable log print the lines they printed before."""
    trace = _recorded(tmp_path)
    vars(follow_watch)["_follow_recovery"](trace, behind=True)
    assert _printed(capsys) == _RECOVERY_LINES

    to_event = event_from_trace
    events = [
        to_event(r, task_id=str(r["task_id"]), attempt_id=str(r["attempt_id"]))
        for r in read_trace_records(trace)
    ]
    log = _OnlyEvents(events)
    monkeypatch.setattr(follow_watch, "_open_event_log", lambda: (_Connection(), log))
    batch = vars(follow_watch)["_durable_follow_batch"](None)
    assert batch is not None
    vars(follow_watch)["_print_follow_batch"](batch[0], started_fresh=batch[2])
    assert _printed(capsys) == _DURABLE_LINES


def test_a_refresh_without_the_durable_log_prints_the_trace_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One whole refresh with the durable log unreachable reads the trace and prints its row (issue #4188)."""
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "_open_event_log", lambda: None)
    _recorded(tmp_path)
    shown = vars(follow_watch)["_follow_once"](tmp_path / "follow-cursor.test")
    printed = _printed(capsys)
    assert shown == (False, None)
    assert printed[-1] == _RECOVERY_LINES[-1]
    assert any("durable log (PostgreSQL)" in line for line in printed[:-1])


def _store_names(source: Path) -> set[str]:
    """The names one file takes from the record store's modules."""
    tree = ast.parse(source.read_text(encoding="utf-8"))
    return {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module in {"dev_org.foundation.state", "dev_org.foundation.state.store"}
        for alias in node.names
    }


def test_no_follow_file_takes_the_whole_record_store() -> None:
    """Every follow file names only small record contracts, never the whole store (issue #3229)."""
    folder = Path(follow_watch.__file__).parent
    assert {path.name: _store_names(path) & {"Store"} for path in folder.glob("*.py")} == {
        path.name: set() for path in folder.glob("*.py")
    }
