"""Issue #1325: an empty split comment does not block a new split proposal.

On 17 December an issue's only split comment said "No split is proposed",
and that comment stopped the idle lane from proposing a real split, with
nothing in the trace to say why.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.test_idle_groom_wired import ANSWER, Board, Engine, split_issue

from dev_org.adapters.agents.groom_proposer import GroomProposer, split_comment
from dev_org.core.board.loop.board_loop.tests.test_idle_lane_grooms import board_issue
from dev_org.core.plan.slices.split.proposal import newest_proposal
from dev_org.model.backlog.backlog_groom import GroomNeed, groom_idle_lane
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]


def idle_lane(issues: list[BoardIssue], board: Board) -> tuple[GroomNeed | None, Events]:
    """Run the idle lane once with the real proposer over a stand-in board and engine."""
    events: Events = []
    served = groom_idle_lane(
        issues,
        GroomProposer(board, Engine(ANSWER), split=SPLIT_STEPS),
        lambda kind, payload: events.append((kind, payload)),
        lane_free=True,
    )
    return served, events


EMPTY_NOTE = (
    "The split pass found no way to split this issue.\n\n"
    "No split is proposed. Split #9 by hand, then take off `needs:split`.\n\n"
    "<!-- devorg:split -->\n"
)


def test_an_issue_with_only_an_empty_split_comment_gets_a_proposal():
    board = Board({"9": [EMPTY_NOTE]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine, split=SPLIT_STEPS)(GroomNeed(split_issue(), "split")) is True

    assert len(engine.briefs) == 1
    found = newest_proposal(board.comments["9"])
    assert found is not None
    assert [part.criteria for part in found[0].parts] == [(1, 2), (3, 4)]


def test_an_issue_with_a_real_split_proposal_is_still_passed_over():
    board = Board({"9": [split_comment(ANSWER, SPLIT_STEPS)]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine, split=SPLIT_STEPS)(GroomNeed(split_issue(), "split")) is False
    assert engine.briefs == []


def test_an_empty_note_after_a_real_proposal_supersedes_it():
    board = Board({"9": [split_comment(ANSWER, SPLIT_STEPS), EMPTY_NOTE]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine, split=SPLIT_STEPS)(GroomNeed(split_issue(), "split")) is True
    assert len(engine.briefs) == 1


def test_the_idle_lane_proposes_a_split_past_an_empty_split_note():
    board = Board({"9": [EMPTY_NOTE]})

    served, events = idle_lane([split_issue()], board)

    assert served is not None
    assert served.issue.external_id == "9"
    assert ("backlog.split_proposed", {"external_id": "9", "title": "issue 9"}) in events
    assert newest_proposal(board.comments["9"]) is not None


def test_an_idle_lane_that_writes_nothing_says_why_for_each_candidate():
    proposed = split_issue()
    human = board_issue("4", labels=("needs:split", "needs:human"))
    board = Board({"9": [split_comment(ANSWER, SPLIT_STEPS)]})

    served, events = idle_lane([proposed, human], board)

    assert served is None
    assert events == [
        (
            "backlog.groom_skipped",
            {
                "candidates": [
                    {"external_id": "4", "title": "issue 4", "why": "it needs a person"},
                    {"external_id": "9", "title": "issue 9", "why": "it already carries a split proposal"},
                ]
            },
        )
    ]
    assert board.comments["9"] == [split_comment(ANSWER, SPLIT_STEPS)]
