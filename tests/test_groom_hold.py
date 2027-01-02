"""Issue #3534: the idle lane hands an issue to a person after two failed proposals.

From 21 December the idle lane tried to split one issue 72 times, and never
reached the four issues that waited behind it.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.plan.groom.groom_hold import MOVE_THEN_REPOINT, FailedProposals, retry_brief
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.entries.commands.work.groom_apply import holder
from dev_org.model.backlog.backlog_groom import SplitProposalRefusedError
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.model.backlog.backlog_groom import GroomNeed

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
    """Fails every proposal for issue 863 and writes one, once, for any other."""

    def __init__(self, board: Board) -> None:
        self.asked: list[str] = []
        self.retries: list[str] = []
        self.written: set[str] = set()
        self.failures = FailedProposals(holder(lambda: board))

    def __call__(self, need: GroomNeed) -> bool:
        self.asked.append(need.issue.external_id)
        self.retries.append(need.retry)
        if need.issue.external_id == "863":
            raise ValueError(ERROR)
        if need.issue.external_id in self.written:
            return False  # it already carries a proposal
        self.written.add(need.issue.external_id)
        return True

    def step(self) -> GroomStep:
        """The proposer as the loop is handed it, with its failure count."""
        return GroomStep(self, failures=self.failures)


def passes(count: int) -> tuple[Board, Proposer, Events]:
    board = Board()
    proposer = Proposer(board)
    events: Events = []
    issues = [issue("863", "1"), issue("3361", "1")]
    for _ in range(count):
        groom_after_empty_look(
            issues, proposer.step(), lambda kind, data: events.append((kind, data)), lane_free=True
        )
    return board, proposer, events


def test_two_failed_proposals_hold_the_issue_with_the_last_error() -> None:
    board, _proposer, events = passes(3)
    assert board.labels == [("863", "stopped")]
    assert len(board.comments) == 1
    assert board.comments[0][0] == "863"
    assert f"> {ERROR}" in board.comments[0][1]
    assert [kind for kind, _ in events].count("backlog.groom_held") == 1


def test_one_failure_does_not_hold_the_issue() -> None:
    board, _proposer, events = passes(1)
    assert board.labels == []
    assert "backlog.groom_held" not in [kind for kind, _ in events]


def test_after_one_failure_the_next_waiting_issue_goes_first_and_the_retry_quotes_the_refusal() -> None:
    """Issue #4941: one refusal of #4260 held the lane eight times while 29 issues waited."""
    _board, proposer, events = passes(3)
    assert proposer.asked == ["863", "3361", "3361", "863"]
    assert proposer.retries[0] == ""
    assert proposer.retries[-1].startswith("An earlier proposal for this issue was refused")
    assert f"> {ERROR}" in proposer.retries[-1]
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

    step = GroomStep(propose, failures=failures)
    for _ in range(2):
        groom_after_empty_look(
            [need_issue], step, lambda kind, data: events.append((kind, data)), lane_free=True
        )
    assert "backlog.groom_hold_failed" in [kind for kind, _ in events]
    assert failures.held == set()


class RefusingProposer(Proposer):
    """Has every proposal for issue 863 refused by the split rules, as #782 was on 24 December."""

    def __call__(self, need: GroomNeed) -> bool:
        if need.issue.external_id == "863":
            self.asked.append(need.issue.external_id)
            raise SplitProposalRefusedError(["the proposal has 1 parts, not between 2 and 6"])
        return super().__call__(need)


def test_two_refused_proposals_hold_the_issue_and_reach_the_next() -> None:
    """On 24 December one refused issue took the idle lane five times a round, and nothing behind it moved."""
    board = Board()
    proposer = RefusingProposer(board)
    events: Events = []
    issues = [issue("863", "1"), issue("3361", "1")]
    for _ in range(3):
        groom_after_empty_look(
            issues, proposer.step(), lambda kind, data: events.append((kind, data)), lane_free=True
        )
    assert board.labels == [("863", "stopped")]
    assert "the proposal has 1 parts" in board.comments[0][1]
    assert proposer.asked == ["863", "3361", "3361", "863"]


TOO_MANY = "one part is not enough: 10 files the last attempt touched, more than 8"


def _refused(external_id: str, reason: str) -> dict[str, object]:
    return {
        "event_type": "split.proposal_refused",
        "payload": {"external_id": external_id, "reasons": [reason]},
    }


def test_a_restart_between_two_refusals_still_holds_the_issue(tmp_path: Path) -> None:
    """Issue #4941: the loop restarts every 30 minutes, so an in-memory count never reached two."""
    trace = tmp_path / "follow.jsonl"
    events: Events = []
    first = RefusingProposer(Board())
    groom_after_empty_look(
        [issue("863", "1")], first.step(), lambda kind, data: events.append((kind, data)), lane_free=True
    )
    trace.write_text(
        "".join(json.dumps({"event_type": kind, "payload": data}) + "\n" for kind, data in events)
    )
    board = Board()
    restarted = RefusingProposer(board)
    restarted.failures = FailedProposals.from_trace(trace, holder(lambda: board))
    groom_after_empty_look(
        [issue("863", "1")], restarted.step(), lambda kind, data: events.append((kind, data)), lane_free=True
    )
    assert board.labels == [("863", "stopped")]
    assert restarted.failures.counts == {"863": 2}


def test_a_kept_whole_issue_starts_its_count_again_after_a_restart() -> None:
    kept = {"event_type": "split.kept_whole", "payload": {"external_id": "863"}}
    failures = FailedProposals.replayed(
        [_refused("863", "x"), kept, _refused("4260", TOO_MANY)], holder(Board)
    )
    assert failures.counts == {"4260": 1}
    assert failures.errors == {"4260": [TOO_MANY]}


def test_a_too_many_files_refusal_is_retried_as_move_then_repoint() -> None:
    brief = retry_brief(TOO_MANY)
    assert f"> {TOO_MANY}" in brief
    assert MOVE_THEN_REPOINT in brief
    assert MOVE_THEN_REPOINT not in retry_brief("the proposal has 1 parts, not between 2 and 6")
