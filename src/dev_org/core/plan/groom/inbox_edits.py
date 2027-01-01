"""A later edit of an accepted outside issue waits as a proposal (epic #4283).

When the board read sees new text on an outside issue the owner already
accepted, the stored task keeps the accepted text. The new text waits in the
inbox as an untrusted proposal, one per issue, and the engine's brief is
built from the accepted text only.
"""

from __future__ import annotations

from dataclasses import dataclass

from dev_org.foundation.state.inbox import EditProposal, ProposalFile


@dataclass(frozen=True)
class IssueText:
    """The title and text of an issue."""

    title: str
    body: str


def note_edit(
    proposals: ProposalFile,
    issue: int,
    accepted: IssueText,
    seen: IssueText,
) -> EditProposal | None:
    """Let ``seen`` wait as a proposal when it differs from the accepted text.

    The same edit seen again adds nothing; a newer edit replaces the one that
    waits. Returns the proposal written, or ``None`` when nothing changed.
    """
    if seen == accepted:
        return None
    waiting = proposals.get(issue)
    if waiting is not None and IssueText(waiting.title, waiting.body) == seen:
        return None
    proposal = EditProposal(issue=issue, title=seen.title, body=seen.body)
    proposals.put(proposal)
    return proposal


def brief_text(accepted: IssueText) -> str:
    """The issue text an engine's brief holds: the accepted text, never a proposal."""
    return f"{accepted.title}\n\n{accepted.body}"


__all__ = ["IssueText", "brief_text", "note_edit"]
