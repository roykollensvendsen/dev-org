"""A test failing with a moving number is a timing test, never a split (issue #5286).

On 27.12 issue #5186 failed three attempts on one test, with ``14 == 8`` and
other counts that changed from run to run, and was asked to be split by hand.
These tests replay its three hand-backs.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.core.observe.flow.flow.same_test_hold import (
    FAILS_KIND,
    MOVING_BRIEF,
    MOVING_EVENT,
    MOVING_KIND,
    HoldSameTest,
    same_test_runs,
)
from dev_org.core.plan.groom.stopped_groom import choose
from dev_org.model.backlog.set_aside import ROUND_MARKER
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL
from dev_org.service.loop.loop_wiring.stopped_step import BoardStopped

TEST = "tests/test_released_pick.py::test_an_issue_whose_delivery_left_no_pr_is_picked_again"
COUNTS = ("assert 14 == 8", "assert 16 == 8", "assert 12 == 8")


def _handbacks(messages: tuple[str, ...]) -> list[dict[str, object]]:
    """Issue #5186's three hand-backs: one red run and one hand-back per pull request."""
    records: list[dict[str, object]] = []
    for number, message in enumerate(messages, start=5190):
        pr = {"pr": str(number), "head_sha": f"{number}abcdef0000"}
        failed = {**pr, "tests": [TEST], "messages": {TEST: message}}
        records.append({"event_type": "ci.failed_again", "payload": failed})
        records.append({"event_type": "ci.handback", "payload": {"pr": str(number), "external_id": "5186"}})
    return records


class _Board:
    """A board that keeps the comments, the body and the labels written on issue #5186."""

    def __init__(self) -> None:
        self.comments: list[str] = []
        self.body = "## Acceptance criteria\n\n- [ ] 1. The issue is picked again.\n"
        self.labels: set[str] = set()

    def issue_comments(self, _external_id: str) -> list[str]:
        return list(self.comments)

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self.comments.append(body)

    def add_issue_label(self, _external_id: str, label: str) -> None:
        self.labels.add(label)

    def remove_issue_label(self, _external_id: str, label: str) -> None:
        self.labels.discard(label)

    def update_issue(self, _external_id: str, fields: dict[str, object]) -> None:
        self.body = str(fields.get("body", self.body))


class _Stopped(BoardStopped):
    """The stopped step without git: no criterion names a test on main."""

    def evidence(self, _issue: BoardIssue) -> tuple[str, ...]:
        return ()

    def allow(self, _number: str, allowed: int) -> None:
        self.allowed = allowed


def _hold(board: _Board, records: list[dict[str, object]]) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []

    def note(_id: str, section: str) -> None:
        board.body = f"{board.body}\n{section}"

    HoldSameTest(
        read=lambda: records,
        hold=board.add_issue_comment,
        emit=lambda kind, payload: events.append((kind, payload)),
        note=note,
    ).step()
    return events


def test_three_hand_backs_with_moving_counts_journal_the_moving_number_and_brief_the_double() -> None:
    board = _Board()
    events = _hold(board, _handbacks(COUNTS))
    moving = [payload for kind, payload in events if kind == MOVING_EVENT]
    assert moving == [{"issue": "5186", "test": TEST, "messages": list(COUNTS)}]
    assert MOVING_BRIEF in board.body
    assert "Fix the test's double, not the code." in board.comments[-1]
    assert f"`{MOVING_KIND}`" in board.comments[-1]


def test_the_same_message_three_times_is_no_moving_number() -> None:
    (run,) = same_test_runs(_handbacks(("assert 14 == 8",) * 3))
    assert not run.moving
    assert run.kind == FAILS_KIND


def test_the_groomer_gives_a_moving_number_one_more_attempt_and_no_split() -> None:
    board = _Board()
    _hold(board, _handbacks(COUNTS))
    issue = BoardIssue(external_id="GH-5186", title="Pick an issue again", body=board.body)
    stopped = _Stopped(lambda: board, Path()).read_stopped(issue)
    assert stopped.diagnosis == MOVING_KIND
    choice = choose(stopped)
    assert choice.action == "rewrite"
    assert NEEDS_SPLIT_LABEL not in choice.add_labels
    assert choice.attempts_allowed == 1
    assert MOVING_BRIEF in choice.body


def test_a_moving_number_that_fails_its_one_more_attempt_is_parked() -> None:
    board = _Board()
    _hold(board, _handbacks(COUNTS))
    step = _Stopped(lambda: board, Path())
    issue = BoardIssue(external_id="GH-5186", title="Pick an issue again", body=board.body)
    step.write_stopped(issue, choose(step.read_stopped(issue)))
    assert ROUND_MARKER in board.comments[-1]
    _hold(board, _handbacks(("assert 15 == 8", "assert 13 == 8", "assert 17 == 8")))
    choice = choose(step.read_stopped(issue))
    assert choice.action == "set_aside"
    assert NEEDS_SPLIT_LABEL not in choice.add_labels
