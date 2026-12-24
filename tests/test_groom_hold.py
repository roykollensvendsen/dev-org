"""Issue #3534: the idle lane hands an issue to a person after two failed proposals.

From 21 December the idle lane tried to split one issue 72 times, and never
reached the four issues that waited behind it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.commands.groom_apply import holder
from dev_org.core.backlog_groom import SplitProposalRefusedError
from dev_org.core.board import BoardIssue
from dev_org.core.groom_hold import FailedProposals
from dev_org.core.idle_groom_round import groom_after_empty_look

if TYPE_CHECKING:
    from dev_org.core.backlog_groom import GroomNeed

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
ERROR = "the engine's split proposal is not JSON: Expecting value"
Events = list[tuple[str, dict[str, object]]]


def issue(number: str, prio: str) -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", f"prio:{prio}", "needs:split"})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=BODY)


class Board:
    """Records the comments and labels the hold writes."""

    def __init__(self) -> None:
        self.comments: list[tuple[str, str]] = []
        self.labels: list[tuple[str, str]] = []

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.labels.append((external_id, label))


class Proposer:
    """Fails every proposal for issue 863 and writes one for any other."""

    def __init__(self, board: Board) -> None:
        self.asked: list[str] = []
        self.failures = FailedProposals(holder(lambda: board))

    def __call__(self, need: GroomNeed) -> bool:
        self.asked.append(need.issue.external_id)
        if need.issue.external_id == "863":
            raise ValueError(ERROR)
        return True


def passes(count: int) -> tuple[Board, Proposer, Events]:
    board = Board()
    proposer = Proposer(board)
    events: Events = []
    issues = [issue("863", "1"), issue("3361", "1")]
    for _ in range(count):
        groom_after_empty_look(
            issues, proposer, lambda kind, data: events.append((kind, data)), lane_free=True
        )
    return board, proposer, events


def test_two_failed_proposals_hold_the_issue_with_the_last_error() -> None:
    board, _proposer, events = passes(2)
    assert board.labels == [("863", "needs:human")]
    assert len(board.comments) == 1
    assert board.comments[0][0] == "863"
    assert f"> {ERROR}" in board.comments[0][1]
    assert [kind for kind, _ in events].count("backlog.groom_held") == 1


def test_one_failure_does_not_hold_the_issue() -> None:
    board, _proposer, events = passes(1)
    assert board.labels == []
    assert "backlog.groom_held" not in [kind for kind, _ in events]


def test_the_next_waiting_issue_is_proposed_after_the_first_is_held() -> None:
    _board, proposer, events = passes(3)
    assert proposer.asked == ["863", "863", "3361"]
    proposed = [data["external_id"] for kind, data in events if kind == "backlog.split_proposed"]
    assert proposed == ["3361"]


def test_a_failed_hold_is_journaled_and_tried_again() -> None:
    def refuse(_need: GroomNeed, _comment: str) -> None:
        msg = "the GitHub App id or key is missing"
        raise RuntimeError(msg)

    failures = FailedProposals(refuse)
    events: Events = []
    need_issue = issue("863", "1")

    def propose(_need: GroomNeed) -> bool:
        raise ValueError(ERROR)

    propose.failures = failures  # type: ignore[attr-defined]
    for _ in range(2):
        groom_after_empty_look(
            [need_issue], propose, lambda kind, data: events.append((kind, data)), lane_free=True
        )
    assert "backlog.groom_hold_failed" in [kind for kind, _ in events]
    assert failures.held == set()


class RefusingProposer(Proposer):
    """Has every proposal for issue 863 refused by the split rules, as #782 was on 24 December."""

    def __call__(self, need: GroomNeed) -> bool:
        self.asked.append(need.issue.external_id)
        if need.issue.external_id == "863":
            raise SplitProposalRefusedError(["the proposal has 1 parts, not between 2 and 6"])
        return True


def test_two_refused_proposals_hold_the_issue_and_reach_the_next() -> None:
    """On 24 December one refused issue took the idle lane five times a round, and nothing behind it moved."""
    board = Board()
    proposer = RefusingProposer(board)
    events: Events = []
    issues = [issue("863", "1"), issue("3361", "1")]
    for _ in range(3):
        groom_after_empty_look(
            issues, proposer, lambda kind, data: events.append((kind, data)), lane_free=True
        )
    assert board.labels == [("863", "needs:human")]
    assert "the proposal has 1 parts" in board.comments[0][1]
    assert proposer.asked == ["863", "863", "3361"]
