"""``dev-org status`` names each ready issue whose text has a fault (BOARD-R51, issue #5701).

Each test drives the command itself; only the board and the durable log are
replaced, so the finder, the door, the view model and both forms of the
overview run as they do for the operator.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.board.issues import ready_faults, status_door
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pytest

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)

GOOD_BODY = """## Why

Serves BOARD-R51.

## Acceptance criteria

- [ ] 1. The first thing holds.
- [ ] 2. The second thing holds.

## Expected files

- src/dev_org/core/example.py

## Depends on

- nothing
"""

NO_CRITERIA = GOOD_BODY.replace(
    "- [ ] 1. The first thing holds.\n- [ ] 2. The second thing holds.\n", "Nothing listed.\n"
)
NO_WHY = GOOD_BODY.replace("## Why\n\nServes BOARD-R51.\n\n", "")
NO_CRITERIA_WORDS = 'no acceptance criteria: no "- [ ]" item, only "Nothing listed."'
DELIVERY = frozenset({"ready", "type:delivery", "prio:2"})


def _issue(
    number: str, body: str, labels: frozenset[str] = DELIVERY, title: str = "A short title"
) -> BoardIssue:
    return BoardIssue(external_id=number, title=title, labels=labels, body=body)


def _board(monkeypatch: pytest.MonkeyPatch, issues: list[BoardIssue]) -> None:
    """The board answers with ``issues``; the durable log has nothing to say."""
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(issues))
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)


def _status(capsys: pytest.CaptureFixture[str], *args: str) -> str:
    capsys.readouterr()
    assert cli.main(["status", *args]) == 0
    return capsys.readouterr().out


def test_status_lists_each_ready_issue_with_its_first_fault(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each ready issue with a fault is named with its number and the parser's first fault."""
    _board(monkeypatch, [_issue("12", NO_CRITERIA), _issue("7", NO_WHY), _issue("9", GOOD_BODY)])
    lines = _status(capsys).splitlines()
    start = lines.index("READY WITH A FAULT 2")
    assert lines[start + 1 : start + 3] == ["  #7 does not say why", f"  #12 {NO_CRITERIA_WORDS}"]
    assert all(len(line) <= 80 for line in lines[start : start + 3])


def test_a_long_fault_line_is_cut_at_80_columns() -> None:
    """A fault whose words would run past 80 columns is cut there."""
    finding = ready_faults.ReadyFault(number="5", code="bad_depends", words="x" * 120)
    lines = status_module.render.ready_fault_lines([finding])
    assert [len(line) for line in lines[1:]] == [80]


def test_not_ready_epic_and_note_only_issues_are_not_listed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue not marked ready, an epic and a text with only a note print no extra line."""
    long_title = "A title that runs well past the sixty characters a title may have"
    _board(
        monkeypatch,
        [
            _issue("3", NO_WHY, labels=frozenset({"type:delivery", "prio:2"})),
            _issue("4", NO_WHY, labels=frozenset({"ready", "type:epic", "prio:2"})),
            _issue("5", GOOD_BODY, title=long_title),
        ],
    )
    out = _status(capsys)
    assert "READY WITH A FAULT" not in out
    assert "does not say why" not in out
    assert ready_faults.ready_faults([_issue("5", GOOD_BODY, title=long_title)]) == []


def test_with_no_finding_the_overview_prints_no_extra_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A board whose ready issues all parse prints the same lines as one where the finder is stilled."""
    _board(monkeypatch, [_issue("9", GOOD_BODY)])
    shown = _status(capsys).splitlines()
    monkeypatch.setattr(status_door, "ready_faults", lambda _issues: [])
    assert _status(capsys).splitlines() == shown


def test_the_json_document_adds_the_findings_and_keeps_its_fields(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` carries the same findings in an added field; every other field is as it was."""
    _board(monkeypatch, [_issue("9", GOOD_BODY), _issue("12", NO_CRITERIA)])
    after = json.loads(_status(capsys, "--json"))
    monkeypatch.setattr(status_door, "ready_faults", lambda _issues: [])
    before = json.loads(_status(capsys, "--json"))
    assert after["ready_faults"] == [{"issue": 12, "code": "no_criteria", "words": NO_CRITERIA_WORDS}]
    assert before.pop("ready_faults") == []
    del after["ready_faults"]
    before.pop("read_at"), after.pop("read_at")
    assert after == before
