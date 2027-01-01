"""The split steps the idle lane's groom proposer is handed (issue #2161).

The core owns what a split proposal is and how it reads; the engine adapter
in ``agents/groom/proposer.py`` only asks the engine and posts the comment.
This seam hands the proposer the core's steps (ADR-DEV-012):

- an engine's parsed answer becomes a ``devorg:split`` comment through the
  same code ``dev-org approve`` reads it with, its thin parts joined, and a
  proposal ``approve`` would refuse is refused here (issue #2097);
- an issue's comments are read for a split proposal that has parts
  (issue #1325).

It also tells the groomer which issues the flow watch holds for a time (issue #3955).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow.hold_and_move_on import HOLD_RECORDS, Hold, holds, issue_number
from dev_org.core.observe.flow.flow.hold_failing_split import HOLD_EVENTS, HOLD_LABEL, HoldFailingSplit
from dev_org.core.observe.flow.flow.rate import read_flow_records
from dev_org.core.plan.slices.split.fit import fit_engine_split
from dev_org.core.plan.slices.split.proposal import SplitError, newest_proposal
from dev_org.core.plan.slices.split.render import render_proposal_comment
from dev_org.model.backlog.backlog_groom import groom_needs
from dev_org.model.slices.released_split import with_saved_tag

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.plan.slices.split.proposal import SplitProposal
    from dev_org.model.board.board import BoardIssue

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


class HoldBoard(Protocol):
    """The board surface holding an issue needs: one label and one comment (issue #3638)."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...


def split_hold_watch(
    trace: Path,
    issues: Callable[[], Sequence[BoardIssue]],
    board: Callable[[], HoldBoard],
    emit: Callable[[str, dict[str, object]], None],
) -> HoldFailingSplit:
    """The flow watch's hold of a failing split, on the trace, the board and the issues it reads.

    The issues waiting for the groomer are the ones ``groom_needs`` would offer
    an idle lane; the hold is ``stopped`` with the comment (issue #4496).
    """

    def waiting() -> list[str]:
        return [need.issue.external_id for need in groom_needs(issues())]

    def hold(external_id: str, comment: str) -> None:
        opened = board()
        opened.add_issue_comment(external_id, comment)
        opened.add_issue_label(external_id, HOLD_LABEL)

    def body_of(external_id: str) -> str:
        return next((issue.body for issue in issues() if issue.external_id == external_id), "")

    def labels_of(external_id: str) -> frozenset[str] | None:
        return next((issue.labels for issue in issues() if issue.external_id == external_id), None)

    return HoldFailingSplit(
        read=lambda: read_flow_records(trace, HOLD_EVENTS),
        waiting=waiting,
        hold=hold,
        emit=emit,
        body_of=body_of,
        labels_of=labels_of,
    )


@dataclass
class TimedHolds:
    """Whether the flow watch holds an issue from the groomer right now (issue #3955).

    The holds are read from the trace, so they outlive a restarted loop. The
    trace is long and one groom round asks once per issue, so it is read again
    only after it has grown.
    """

    trace: Path
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    _size: int = -1
    _holds: dict[str, Hold] = field(default_factory=dict)

    def __call__(self, issue: BoardIssue) -> bool:
        """True while a hold on the issue still stands for its current body."""
        hold = self._read().get(issue_number(issue.external_id))
        return hold is not None and hold.stands(issue.body, self.clock())

    def _read(self) -> dict[str, Hold]:
        try:
            size = self.trace.stat().st_size
        except OSError:  # no trace yet, so nothing is held
            return {}
        if size != self._size:
            self._size, self._holds = size, holds(read_flow_records(self.trace, HOLD_RECORDS))
        return self._holds
