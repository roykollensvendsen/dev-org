"""The loop's cheap reading of line 1 says what ``dev-org status`` says (issue #5614).

``FirstLine`` takes the board as the last look kept it and only the trace's new
lines. Each test compares its words with the whole overview's own first line.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org import board_wiring, loop_control, settings
from dev_org.commands import status as status_module
from dev_org.commands.status.first_line import FirstLine, NeedRecords
from dev_org.commands.status.render import overview_lines
from dev_org.core.board import BoardIssue
from dev_org.state.models import Attempt, Task
from dev_org.state.store import InMemoryStore
from dev_org.trace_records.trace import read_trace_records

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2026, 12, 15, 14, 0, tzinfo=UTC).astimezone()

#: One issue for each way to need the operator, and three that do not.
_LABELS = {
    "1": {"ready", "partial"},
    "2": {"needs:human"},
    "3": {"type:epic", "needs:decision"},
    "4": {"ready"},
    "5": {"ready"},
    "6": {"ready"},
    "7": {"ready"},
}

#: The newest attempt of an issue: 4 asks, 5 was stopped, 6 runs, 7 asked before but failed since.
_ATTEMPTS = (("4", "waiting"), ("5", "interrupted"), ("6", "running"), ("7", "waiting"), ("7", "failed"))


def _record(event: str, **payload: object) -> dict[str, object]:
    """One trace record of the loop."""
    return {"event_type": event, "occurred_at": NOW.isoformat(), "payload": payload}


_STALL = _record("flow.stalled", rule="green_not_armed", subject="PR #11")
_TRACE = [
    _STALL,
    _record("flow.stalled", rule="green_not_armed", subject="PR #12"),
    _record("loop.merge", **{"pass": "nothing"}),
    _record("flow.unstalled", rule="green_not_armed", subject="PR #12"),
    _record("flow.stalled", rule="red", subject="PR #13", blocked_by="PR #14"),
    _record("flow.relieved", blocker="PR #14"),
    _record("loop.paused", reason="no_credit", error="none left", asks="add credit"),
]


def _store() -> InMemoryStore:
    """The attempts of ``_ATTEMPTS``, each started an hour after the one before."""
    log = InMemoryStore()
    for hour, (number, status) in enumerate(_ATTEMPTS):
        task = f"t-GH-{number}"
        log.save_task(Task(id=task, organization_id="roy", project_id="dev-org", title=number))
        started = NOW - timedelta(hours=len(_ATTEMPTS) - hour)
        log.save_attempt(Attempt(id=f"a-{hour}", task_id=task, status=status, started_at=started))  # type: ignore[arg-type]
    return log


def _write(trace: pathlib.Path, records: list[dict[str, object]]) -> None:
    """Add ``records`` to the trace, one JSON line each."""
    with trace.open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(record) + "\n" for record in records)


@pytest.fixture
def trace(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A hub where issues and the trace both hold needs; returns its trace file."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_store", _store)
    board = [BoardIssue(external_id=n, title=n, labels=frozenset(names)) for n, names in _LABELS.items()]
    monkeypatch.setattr(status_module, "_board", lambda _repo: board)
    monkeypatch.setattr(board_wiring, "kept_open_issues", lambda: board)
    path = tmp_path / "follow.jsonl"
    _write(path, _TRACE)
    return path


def _overview_line(trace: pathlib.Path) -> str:
    """Line 1 as ``dev-org status`` prints it, from the whole trace and the whole log."""
    return overview_lines(status_module.read_overview(read_trace_records(trace)))[0]


def test_the_line_counts_what_the_overview_counts(trace: pathlib.Path) -> None:
    """Four issues, one open stall and the provider's refusal need the operator."""
    assert FirstLine()() == _overview_line(trace) == "6 need you"


def _lose_the_log(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_module, "_store", lambda: None)


def _lose_the_board(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_repo: str) -> list[BoardIssue]:
        message = "GitHub does not answer"
        raise RuntimeError(message)

    monkeypatch.setattr(status_module, "_board", refuse)
    monkeypatch.setattr(board_wiring, "kept_open_issues", lambda: None)


def _stop_the_loop(_monkeypatch: pytest.MonkeyPatch) -> None:
    loop_control.STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    loop_control.STOP_MARKER.write_text("operator", encoding="utf-8")


@pytest.mark.parametrize(
    ("trouble", "opens"),
    [(_lose_the_log, "LOG DOWN: "), (_lose_the_board, "LOOP PAUSED: "), (_stop_the_loop, "loop stopped: ")],
)
def test_the_line_opens_with_the_overview_s_alarm(
    trace: pathlib.Path, monkeypatch: pytest.MonkeyPatch, trouble: object, opens: str
) -> None:
    """A lost log, a lost board and a stopped loop are named as the overview names them."""
    trouble(monkeypatch)  # type: ignore[operator]
    line = FirstLine()()
    assert line == _overview_line(trace)
    assert line.startswith(opens)


def test_the_kept_board_is_read_instead_of_github(
    trace: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the last look's copy is fresh, no live read is made."""
    expected = _overview_line(trace)
    asked: list[str] = []
    monkeypatch.setattr(status_module, "_board", asked.append)
    assert FirstLine()() == expected
    assert asked == []


def test_a_later_reading_follows_the_trace(trace: pathlib.Path) -> None:
    """The same reader sees a need cleared, and a trace that was replaced."""
    read = FirstLine()
    assert read() == "6 need you"

    _write(trace, [_record("loop.resumed")])
    assert read() == _overview_line(trace) == "5 need you"

    fresh = trace.with_name("fresh.jsonl")
    _write(fresh, [_record("loop.started")])
    fresh.replace(trace)
    assert read() == _overview_line(trace) == "4 need you"


def test_a_line_still_being_written_is_read_when_it_is_whole(tmp_path: pathlib.Path) -> None:
    """Half a line is left alone, then read once; a broken line is skipped."""
    path = tmp_path / "trace.jsonl"
    whole = json.dumps(_STALL)
    path.write_text('{"flow.stalled": broken\n' + whole[:40], encoding="utf-8")
    needs = NeedRecords(path)
    assert needs.read() == []

    with path.open("a", encoding="utf-8") as handle:
        handle.write(whole[40:] + "\n")
    assert needs.read() == [_STALL]
    assert needs.read() == [_STALL]


def test_a_missing_trace_holds_no_need(tmp_path: pathlib.Path) -> None:
    """A hub that has written no trace yet has nothing to count there."""
    assert NeedRecords(tmp_path / "none.jsonl").read() == []
