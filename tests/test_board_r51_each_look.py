"""One look of the loop finds the four board faults, and ``dev-org status`` lists each (BOARD-R51, issue #6120).

The four faults: an issue marked ready whose text has a fault, an open draft
of dev-org's own whose issue is closed, a merged pull request whose issue
stays open, and a running delivery with no sign of life. A look runs the
loop's own finders for each: the merge step with its stall watch, the dead
draft step the merge service runs, the quiet watch of the board loop, and the
ready-fault finder the overview reads. Then ``dev-org status`` runs as the
operator runs it, over the same board, trace and stall memory.
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests import test_stall_merged_issue_open as merged_open_test
from tests.test_status_ready_faults import DELIVERY, GOOD_BODY, NO_CRITERIA

from dev_org import cli
from dev_org.core.board.issues.ready_faults import ready_faults
from dev_org.core.board.loop.board_loop.quiet_lanes import LastSign, QuietWatch
from dev_org.core.merge.drafts.dead_draft import drop_dead_drafts
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.models import Attempt
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pytest
    from tests.test_stall_merged_issue_open import Loop

#: The merge step and stall watch over a stand-in GitHub, as issue #5683's test builds them.
loop = merged_open_test.loop

READY_FAULT, MERGED_OPEN, QUIET, CLOSED_FOR_DRAFT = "12", "41", "44", "43"
DRAFT_PR, MERGED_PR = "61", 51


class DraftGateway:
    """The two gateway calls the dead-draft step makes; it keeps each draft it closed."""

    def __init__(self, closed: set[str]) -> None:
        self.closed = closed
        self.released: list[str] = []

    def closed_issue_numbers(self, issues: list[str]) -> list[str]:
        return [issue for issue in issues if issue in self.closed]

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha
        self.released.append(pr)
        return f"partial/{issue}/20261230"


class Board:
    """The board one look reads: its open issues, its own drafts, and the quiet watch's clock."""

    def __init__(self, loop: Loop, *, faulty: bool) -> None:
        body = NO_CRITERIA if faulty else GOOD_BODY
        self.issues = [_issue(READY_FAULT, body), _issue(MERGED_OPEN, GOOD_BODY), _issue(QUIET, GOOD_BODY)]
        self.drafts = [_draft(CLOSED_FOR_DRAFT if faulty else MERGED_OPEN)]
        self.gateway = DraftGateway({CLOSED_FOR_DRAFT})
        silent = timedelta(minutes=20 if faulty else 2)
        self.last_sign = loop.now - silent
        self.quiet = QuietWatch(
            last_sign=lambda _issue: LastSign(self.last_sign, f"a-{QUIET}"), now=lambda: loop.now
        )
        loop.github.put(int(MERGED_OPEN))
        if faulty:
            loop.merged(MERGED_PR, f"Closes #{MERGED_OPEN}")


def _issue(number: str, body: str) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"Part {number}", labels=DELIVERY, body=body)


def _draft(issue: str) -> SimpleNamespace:
    branch = f"devorg/{issue}-old-work"
    return SimpleNamespace(
        number=DRAFT_PR, branch=branch, draft=True, is_own=True, is_partial=False, head_sha="abc"
    )


def _look(loop: Loop, board: Board) -> list[str]:
    """One look: the merge step, the dead-draft step, the quiet watch and the ready-fault finder."""
    loop.look()
    board.drafts = drop_dead_drafts(
        board.gateway, board.drafts, lambda kind, payload, _words: _trace(loop, kind, payload)
    )
    running = [issue for issue in board.issues if issue.external_id == QUIET]
    board.quiet.look(running, lambda kind, payload: _trace(loop, kind, payload))
    return [finding.number for finding in ready_faults(board.issues)]


def _trace(loop: Loop, kind: str, payload: dict[str, object]) -> None:
    """Keep one record as the loop's event sink does: in the records and in the trace file."""
    loop.records.append((kind, payload))
    loop.append(
        json.dumps({"event_type": kind, "occurred_at": loop.now.isoformat(), "payload": payload}) + "\n"
    )


def _findings(loop: Loop) -> list[tuple[str, str]]:
    """Each fault the looks recorded, as its kind and the issue it names."""
    kinds = {"flow.stalled": "subject", "merge.dead_draft_closed": "issue", "delivery.quiet": "external_id"}
    return [(kind, str(payload[kinds[kind]])) for kind, payload in loop.records if kind in kinds]


def _status(
    loop: Loop, board: Board, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> str:
    """``dev-org status`` over the look's board; the running issue has a live attempt."""
    attempt = Attempt(
        id=f"a-{QUIET}",
        task_id=f"t-GH-{QUIET}",
        status="running",
        started_at=loop.now - timedelta(minutes=15),
    )
    monkeypatch.setattr(status_module, "_now", lambda: loop.now)
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(board.issues))
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(
        status_module, "_attempt_of", lambda _store, number: attempt if number == QUIET else None
    )
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: board.last_sign)
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    return capsys.readouterr().out


def test_one_look_records_each_of_the_four_faults_once(loop: Loop) -> None:
    """The first look finds all four; a second look records none of them again."""
    board = Board(loop, faulty=True)
    assert _look(loop, board) == [READY_FAULT]
    assert _look(loop, board) == [READY_FAULT]
    assert sorted(_findings(loop)) == [
        ("delivery.quiet", QUIET),
        ("flow.stalled", f"issue #{MERGED_OPEN}"),
        ("merge.dead_draft_closed", CLOSED_FOR_DRAFT),
    ]
    assert board.gateway.released == [DRAFT_PR]


def test_status_lists_each_of_the_four_faults_with_its_number(
    loop: Loop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each fault has a line in the overview that names its issue or pull request."""
    board = Board(loop, faulty=True)
    _look(loop, board)
    lines = _status(loop, board, monkeypatch, capsys).splitlines()
    assert lines[lines.index("READY WITH A FAULT 1") + 1].startswith(f"  #{READY_FAULT} ")
    assert f"  PR #{DRAFT_PR} closed: its issue #{CLOSED_FOR_DRAFT} is closed" in lines
    needs_you = lines[lines.index("NEEDS YOU 1") :]
    assert any(
        line.startswith(f"  issue #{MERGED_OPEN}  stalled: its pull request merged") for line in needs_you
    )
    assert [lines[index - 1].split()[1] for index in _quiet_rows(lines)] == [f"#{QUIET}"]


def _quiet_rows(lines: list[str]) -> list[int]:
    """Where the RUNNING block says a delivery is quiet; the line before names its issue."""
    return [index for index, line in enumerate(lines) if "quiet, running" in line]


def test_a_look_over_a_clean_board_records_nothing_and_adds_no_line(
    loop: Loop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With none of the four faults, the look records nothing and the overview names none."""
    board = Board(loop, faulty=False)
    assert _look(loop, board) == []
    assert _findings(loop) == []
    out = _status(loop, board, monkeypatch, capsys)
    for words in (
        "READY WITH A FAULT",
        "CLOSED ON A CLOSED ISSUE",
        "the issue is still open",
        "quiet, running",
    ):
        assert words not in out
