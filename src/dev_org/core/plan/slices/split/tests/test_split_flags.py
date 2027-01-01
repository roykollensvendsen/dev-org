"""One pass over a whole board offers each large issue a split once (issue #2600)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Any

import pytest

from dev_org.core.plan.slices.split import SPLIT_MARKER, SplitPart, SplitProposal, flag_split_needs
from dev_org.core.plan.slices.split.carry_out import choose_split_offer
from dev_org.model.board.board import BoardIssue

_LONG = "The orders page needs an export that also totals by customer and day"
_SHORT = "The orders page has an export"
_FOUR = "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n- [ ] Three.\n- [ ] Four.\n"
_TWO = "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n"
_DELIVERY = frozenset({"type:delivery"})
_MARKED = _DELIVERY | {"needs:split"}


def _issue(number: str, **facts: object) -> BoardIssue:
    """A delivery issue with four criteria, so too large unless ``facts`` say otherwise."""
    known: dict[str, object] = {"title": "Export", "labels": _DELIVERY, "body": _FOUR}
    return BoardIssue(external_id=number, **{**known, **facts})  # type: ignore[arg-type]


class _Board:
    """Issues in memory; as on GitHub, adding a label that is there changes nothing."""

    def __init__(self, *issues: BoardIssue) -> None:
        self.issues = {issue.external_id: issue for issue in issues}
        self.comments: dict[str, list[str]] = defaultdict(list)
        self.renamed: list[str] = []
        self.labelled: list[str] = []

    def listed(self) -> list[BoardIssue]:
        return list(self.issues.values())

    def read_issue(self, external_id: str) -> dict[str, object]:
        issue = self.issues[external_id]
        return {"external_id": external_id, "body": issue.body, "labels": sorted(issue.labels)}

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments[external_id])

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.issues[external_id] = replace(self.issues[external_id], title=str(fields["title"]))
        self.renamed.append(external_id)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments[external_id].append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        issue = self.issues[external_id]
        if label not in issue.labels:
            self.issues[external_id] = replace(issue, labels=issue.labels | {label})
            self.labelled.append(external_id)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        issue = self.issues[external_id]
        self.issues[external_id] = replace(issue, labels=issue.labels - {label})


def _proposal(external_id: str) -> SplitProposal:
    """Two parts that cover the four criteria of one issue."""
    number = int(external_id)
    kept = SplitPart(part=1, criteria=(1, 2), issue=number)
    new = SplitPart(
        part=2,
        criteria=(3, 4),
        title="The export has one row for each order line",
        depends_on=(number,),
        expected_files=("shop/export.py",),
    )
    return SplitProposal(kind="split", parts=(kept, new))


def _statuses(board: _Board, *, engine: bool) -> dict[str, str]:
    """What one pass over the board did with each issue it acted on."""
    flags = flag_split_needs(
        board,
        board.listed(),
        propose=_proposal if engine else None,
        shorten_title=lambda _old: _SHORT,
    )
    return {flag.external_id: flag.status for flag in flags}


def _mixed_board() -> _Board:
    """Issues to pass over, one to rename, one to flag, and two the owner marked."""
    board = _Board(
        _issue("1", labels=_MARKED | {"type:epic"}),
        _issue("2", has_open_pr=True),
        _issue("3", has_branch=True),
        _issue("4", body=_TWO),
        _issue("5"),
        _issue("draft-6"),
        _issue("7", title=_LONG, body=_TWO),
        _issue("8"),
        _issue("9", labels=_MARKED),
        _issue("10", title=_LONG, body=_TWO, labels=_MARKED),
    )
    board.comments["5"].append(SPLIT_MARKER)
    return board


def test_one_pass_gives_every_issue_its_own_result() -> None:
    for engine, asked in ((False, "flagged"), (True, "proposed")):
        board = _mixed_board()
        assert _statuses(board, engine=engine) == {"7": "renamed", "8": asked, "9": asked, "10": asked}
        written = {number for number, comments in board.comments.items() if comments}
        assert written == {"5", "7", "8", "9", "10"}
        assert board.comments["5"] == [SPLIT_MARKER]
        # Issues #9 and #10 carry the owner's own label: neither renamed nor labelled again.
        assert (board.renamed, board.labelled) == (["7"], ["8"])
        assert board.issues["10"].title == _LONG


class _ReadOnlyBoard(_Board):
    """The same board, but any write fails the test."""

    def _refuse(self, *_args: Any, **_kwargs: Any) -> None:
        pytest.fail("choosing an issue wrote to the board")

    update_issue = add_issue_comment = add_issue_label = remove_issue_label = _refuse


def test_choosing_an_issue_writes_nothing() -> None:
    mixed = _mixed_board()
    board = _ReadOnlyBoard(*mixed.listed())
    board.comments = mixed.comments
    offers = [offer for issue in board.listed() if (offer := choose_split_offer(board, issue))]
    assert {offer.issue.external_id: offer.asked_by_owner for offer in offers} == {
        "7": False,
        "8": False,
        "9": True,
        "10": True,
    }


def test_a_second_pass_never_asks_the_owner_again() -> None:
    board = _mixed_board()
    _statuses(board, engine=True)
    before = {number: list(comments) for number, comments in board.comments.items()}
    board.remove_issue_label("8", "needs:split")  # the owner keeps the issue whole
    assert _statuses(board, engine=True) == {}
    assert {number: comments for number, comments in board.comments.items() if comments} == {
        number: comments for number, comments in before.items() if comments
    }
    assert (board.renamed, board.labelled) == (["7"], ["8"])
