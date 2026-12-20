"""The split steps the idle lane's groom proposer is handed (issue #2161).

The core owns what a split proposal is and how it reads; the engine adapter
in ``agents/groom_proposer.py`` only asks the engine and posts the comment.
This seam hands the proposer the core's steps (ADR-DEV-012):

- an engine's parsed answer becomes a ``devorg:split`` comment through the
  same code ``dev-org approve`` reads it with, its thin parts joined, and a
  proposal ``approve`` would refuse is refused here (issue #2097);
- an issue's comments are read for a split proposal that has parts
  (issue #1325).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.released_split import with_saved_tag
from dev_org.core.split.fit import fit_engine_split
from dev_org.core.split.proposal import SplitError, newest_proposal
from dev_org.core.split.render import render_proposal_comment

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.split.proposal import SplitProposal

FIRST_PARAGRAPH = "An idle lane proposes this split. Run `dev-org approve` on this issue to carry it out."


class CoreSplitSteps:
    """The core's split rules, in the shape the groom proposer asks for."""

    def comment(self, data: dict[str, object], *, issue: int | None, body: str, tag: str) -> str:
        """The ``devorg:split`` comment for the engine's proposal; ValueError when unreadable.

        Given the ``issue`` and its ``body``, the proposal is also checked as
        ``dev-org approve`` checks it, and refused when it would not pass.
        ``tag`` names a released partial's saved work, added to every slice's why.
        """
        return render_split(fit_engine_split(data, issue=issue, body=body), tag=tag)

    def proposes_parts(self, comments: Sequence[str]) -> bool:
        """Whether the issue's newest split comment proposes at least one part.

        A split note that says ``No split is proposed.`` carries no parts, so it
        does not stand in the way of a new proposal (issue #1325). A marked
        comment too malformed to read still counts, so the lane does not pile
        new proposals on a comment a person has to fix first.
        """
        try:
            newest = newest_proposal(comments)
        except SplitError:
            return True
        return newest is not None and bool(newest[0].parts)


def render_split(proposal: SplitProposal, *, tag: str = "") -> str:
    """The ``devorg:split`` comment for a proposal, with a released partial's ``tag`` in every why."""
    parts = tuple(replace(part, why=with_saved_tag(part.why, tag)) for part in proposal.parts)
    return render_proposal_comment(replace(proposal, parts=parts), first_paragraph=FIRST_PARAGRAPH)


#: The steps every caller that builds a groom proposer hands it.
SPLIT_STEPS = CoreSplitSteps()
