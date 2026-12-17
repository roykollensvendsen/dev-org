"""Issue #1325: an empty split comment does not block a new split proposal.

On 17 December an issue's only split comment said "No split is proposed",
and that comment stopped the idle lane from proposing a real split, with
nothing in the trace to say why.
"""

from __future__ import annotations

from tests.test_idle_groom_wired import ANSWER, Board, Engine, split_issue

from dev_org.agents.groom_proposer import GroomProposer, split_comment
from dev_org.core.backlog_groom import GroomNeed
from dev_org.core.split.proposal import newest_proposal

EMPTY_NOTE = (
    "The split pass found no way to split this issue.\n\n"
    "No split is proposed. Split #9 by hand, then take off `needs:split`.\n\n"
    "<!-- devorg:split -->\n"
)


def test_an_issue_with_only_an_empty_split_comment_gets_a_proposal():
    board = Board({"9": [EMPTY_NOTE]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine)(GroomNeed(split_issue(), "split")) is True

    assert len(engine.briefs) == 1
    found = newest_proposal(board.comments["9"])
    assert found is not None
    assert [part.criteria for part in found[0].parts] == [(1,), (2,)]


def test_an_issue_with_a_real_split_proposal_is_still_passed_over():
    board = Board({"9": [split_comment(ANSWER)]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine)(GroomNeed(split_issue(), "split")) is False
    assert engine.briefs == []


def test_an_empty_note_after_a_real_proposal_supersedes_it():
    board = Board({"9": [split_comment(ANSWER), EMPTY_NOTE]})
    engine = Engine(ANSWER)

    assert GroomProposer(board, engine)(GroomNeed(split_issue(), "split")) is True
    assert len(engine.briefs) == 1
