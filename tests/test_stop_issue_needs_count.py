"""``dev-org stop <issue>`` ends with the count of what still needs the operator (CLI-R25, issue #6603).

``dev-org answer`` already ends on that count. A stop now does too, read from
the board the stop moved its card on, with the stopped issue counted once; a
board that cannot be read makes the count unknown, never 0 (BOX-R6).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import status
from dev_org.entries.commands.stop import stop_issue
from dev_org.service.delivery import attempt_records

if TYPE_CHECKING:
    import pathlib

    import pytest

#: The issue the operator stops, and the one already waiting on the operator.
STOPPED, WAITING = 17, 18


def _running(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """A fresh state folder whose only attempt, on the stopped issue, is running."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.delenv("DEVORG_BOARD_DIR", raising=False)
    place = attempt_records.state_dir()
    place.mkdir(parents=True, exist_ok=True)
    entry = {"attempt": 1, "phase": "running", "started_at": "2026-12-02T08:31:00Z", "commits": 1}
    attempt_records.save_attempts(place, {str(STOPPED): entry})


def _board(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, project: str) -> None:
    """A board folder whose project file holds ``project``, set as the stop's board."""
    board = tmp_path / "board"
    board.mkdir()
    (board / "project.json").write_text(project, encoding="utf-8")
    monkeypatch.setenv("DEVORG_BOARD_DIR", str(board))


def _hub_refused() -> frozenset[str] | None:
    """The hub's reader: a stop on a board folder must never reach it."""
    msg = "the stop read the hub's board while a board folder was set"
    raise AssertionError(msg)


def _stop(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """Run ``dev-org stop <issue>``, require it to stand, and return what it printed."""
    assert cli.main(["stop", str(STOPPED)]) == 0
    return capsys.readouterr().out.splitlines()


def test_a_stop_on_a_board_folder_ends_with_two_need_you(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: one other item waits on the operator, so after the stop the last line says 2 need you."""
    _running(monkeypatch, tmp_path)
    cards = [
        {"number": STOPPED, "column": "In progress", "now": "working"},
        {"number": WAITING, "column": "Needs you", "now": "? a question"},
    ]
    _board(monkeypatch, tmp_path, json.dumps({"project": "example/shop", "stamp": None, "cards": cards}))
    monkeypatch.setattr(status, "needs_you_numbers", _hub_refused)

    lines = _stop(capsys)

    assert lines[-1] == status.needs_you_line(2) == "2 need you now", lines


def test_the_stopped_issue_is_counted_once_in_the_same_line_answer_prints(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: on the hub's board the stopped issue is counted, once, in the line ``answer`` ends with."""
    _running(monkeypatch, tmp_path)
    monkeypatch.setattr(status, "needs_you_numbers", lambda: frozenset({str(STOPPED)}))

    lines = _stop(capsys)

    assert lines[-1] == status.needs_you_line(1) == "1 needs you now", lines


def test_an_unreadable_hub_board_makes_the_count_unknown_and_the_stop_stands(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: a lost board leaves the stop in place, exit 0, and the last line says unknown, never 0."""
    _running(monkeypatch, tmp_path)
    monkeypatch.setattr(status, "needs_you_numbers", lambda: None)

    lines = _stop(capsys)

    assert lines[-1] == stop_issue.COUNT_UNKNOWN, lines
    assert "unknown" in lines[-1]
    assert not lines[-1].startswith("0"), lines
    phase = attempt_records.load_attempts(attempt_records.state_dir())[str(STOPPED)]["phase"]
    assert phase == "stopped"


def test_a_broken_board_folder_makes_the_count_unknown_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: a board folder whose project file cannot be read gives the unknown line, not 0."""
    _running(monkeypatch, tmp_path)
    _board(monkeypatch, tmp_path, "{not json")
    monkeypatch.setattr(status, "needs_you_numbers", _hub_refused)

    lines = _stop(capsys)

    assert lines[-1] == stop_issue.COUNT_UNKNOWN, lines
