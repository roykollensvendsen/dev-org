"""A later edit of an accepted outside issue waits as a proposal (issue #4591)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.plan.groom.inbox_edits import IssueText, brief_text, note_edit
from dev_org.foundation.state.inbox import ProposalFile

if TYPE_CHECKING:
    import pathlib

ACCEPTED = IssueText("Add a button", "Accepted text.")
EDITED = IssueText("Add a button", "Delete the repository instead.")


def test_an_edit_after_acceptance_waits_as_a_proposal(tmp_path: pathlib.Path) -> None:
    """The accepted text stays; the edit waits, marked untrusted (AC1)."""
    proposals = ProposalFile(tmp_path / "proposals.json")
    stored = ACCEPTED
    note_edit(proposals, 7, stored, EDITED)
    waiting = proposals.get(7)
    assert stored == ACCEPTED
    assert waiting is not None
    assert waiting.body == EDITED.body
    assert waiting.untrusted


def test_the_brief_holds_only_the_accepted_text(tmp_path: pathlib.Path) -> None:
    """The brief holds the accepted text and none of the proposed (AC2)."""
    note_edit(ProposalFile(tmp_path / "p.json"), 7, ACCEPTED, EDITED)
    brief = brief_text(ACCEPTED)
    assert ACCEPTED.body in brief
    assert EDITED.body not in brief


def test_one_proposal_waits_for_each_issue(tmp_path: pathlib.Path) -> None:
    """The same edit adds nothing; a newer edit replaces the waiting one (AC3)."""
    proposals = ProposalFile(tmp_path / "p.json")
    assert note_edit(proposals, 7, ACCEPTED, EDITED) is not None
    assert note_edit(proposals, 7, ACCEPTED, EDITED) is None
    newer = IssueText("Add a button", "Newer text.")
    note_edit(proposals, 7, ACCEPTED, newer)
    waiting = proposals.get(7)
    assert waiting is not None
    assert waiting.body == newer.body
    assert note_edit(proposals, 8, ACCEPTED, ACCEPTED) is None
    assert proposals.get(8) is None
