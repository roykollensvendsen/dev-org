"""``dev-org audit`` finds the four board faults on demand (BOARD-R51, issue #6775).

The command runs through the real command line, over a stand-in for the
board, the pull requests, the merges and the trace, so what is proven is what
the operator types.
"""

from __future__ import annotations

import json
import time

import pytest
from tests.test_status_ready_faults import DELIVERY, GOOD_BODY, NO_CRITERIA

from dev_org import cli
from dev_org.core.observe.watch.audit_door import OpenHold, TraceRow
from dev_org.core.observe.watch.stall_memory import MERGED_ISSUE_OPEN
from dev_org.entries.cli.help_examples import SHOWN
from dev_org.entries.commands import audit as audit_module
from dev_org.model.board.board import BoardIssue

READY_FAULT, CLOSED, MERGED_OPEN, QUIET = "12", "43", "41", "44"


class Board:
    """The reads of one board; ``faulty`` puts each of the four faults on it."""

    def __init__(self, *, faulty: bool, reachable: bool = True) -> None:
        self.faulty = faulty
        self.reachable = reachable

    def open_issues(self) -> list[BoardIssue]:
        if not self.reachable:
            raise OSError("gh: could not connect to api.github.com")
        body = NO_CRITERIA if self.faulty else GOOD_BODY
        numbers = (READY_FAULT, MERGED_OPEN, QUIET)
        return [
            BoardIssue(
                external_id=n,
                title=f"Part {n}",
                labels=DELIVERY,
                body=body if n == READY_FAULT else GOOD_BODY,
            )
            for n in numbers
        ]

    def open_holds(self) -> list[OpenHold]:
        issue = CLOSED if self.faulty else QUIET
        return [OpenHold(pr="61", branch=f"devorg/{issue}-old-work", issue=issue)]

    def closed_issue_numbers(self) -> set[str]:
        return {CLOSED}

    def stalls(self) -> list[dict[str, object]]:
        issue = MERGED_OPEN if self.faulty else CLOSED
        return [{"rule": MERGED_ISSUE_OPEN, "subject": f"issue #{issue}", "age_minutes": 30}]

    def trace(self) -> list[TraceRow]:
        silent = 20 * 60 if self.faulty else 60
        return [TraceRow(number=QUIET, status="running", last_ts=time.time() - silent)]


def _run(board: Board, monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    """``dev-org audit`` through the real command line, over ``board``."""
    monkeypatch.setattr(audit_module, "_look_source", lambda _repo: board)
    return cli.main(["audit", *argv])


def test_audit_prints_each_board_fault_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each of the four faults has one line within 80 columns that names its issue; exit 1."""
    assert _run(Board(faulty=True), monkeypatch) == 1
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[:2] for line in lines[:-1]] == [
        [f"#{READY_FAULT}", "ready_fault"],
        [f"#{CLOSED}", "closed_issue_pr"],
        [f"#{MERGED_OPEN}", "merged_open"],
        [f"#{QUIET}", "quiet"],
    ]
    assert lines[-1] == "dev-org audit: 4 board faults."
    assert max(len(line) for line in lines) <= 80


def test_audit_exits_0_on_a_clean_board(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With none of the four faults, the command says so and exits 0."""
    assert _run(Board(faulty=False), monkeypatch) == 0
    assert capsys.readouterr().out == "dev-org audit: none of the four board faults.\n"


def test_audit_json_prints_the_same_findings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--json`` prints one dev-org.audit.v1 object with the same four findings."""
    assert _run(Board(faulty=True), monkeypatch, "--json") == 1
    document = json.loads(capsys.readouterr().out)
    assert document["schema"] == "dev-org.audit.v1"
    assert document["count"] == 4
    assert [(f["kind"], f["issue"]) for f in document["findings"]] == [
        ("ready_fault", READY_FAULT),
        ("closed_issue_pr", CLOSED),
        ("merged_open", MERGED_OPEN),
        ("quiet", QUIET),
    ]


def test_audit_exits_3_when_github_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """GitHub out of reach exits 3; the command has its help text and runs its own examples."""
    assert _run(Board(faulty=False, reachable=False), monkeypatch) == 3
    assert "the board cannot be read" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["audit", "--help"])
    assert "dev-org audit --json" in capsys.readouterr().out
    for example in SHOWN["audit"].examples:
        assert _run(Board(faulty=False), monkeypatch, *example.split()[2:]) == 0
