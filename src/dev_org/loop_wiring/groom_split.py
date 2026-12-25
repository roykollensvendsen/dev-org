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

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.backlog_groom import groom_needs
from dev_org.core.flow import hold_and_move_on
from dev_org.core.flow.hold_failing_split import HOLD_EVENTS, HOLD_LABEL, HoldFailingSplit
from dev_org.core.flow.rate import read_flow_records
from dev_org.core.released_split import with_saved_tag
from dev_org.core.split.fit import fit_engine_split
from dev_org.core.split.proposal import SplitError, newest_proposal
from dev_org.core.split.render import render_proposal_comment

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from dev_org.core.backlog_groom import GroomNeed
    from dev_org.core.board import BoardIssue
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
    an idle lane; the hold is ``needs:human`` with the comment.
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


def _now() -> datetime:
    return datetime.now(UTC)


def hold_and_move_on_watch(
    trace: Path, issues: Callable[[], Sequence[BoardIssue]], emit: Callable[[str, dict[str, object]], None]
) -> hold_and_move_on.HoldAndMoveOn:
    """The flow watch's timed hold of a top blocker whose split keeps failing (issue #3955)."""

    def body_of(item: str) -> str:
        found = (issue.body for issue in issues() if issue.external_id.removeprefix("GH-") == item)
        return next(found, "")

    return hold_and_move_on.HoldAndMoveOn(
        read=lambda: read_flow_records(trace, hold_and_move_on.EVENTS), emit=emit, clock=_now, body_of=body_of
    )


class FailureCounter(Protocol):
    """The groom round's counter of failed proposals, as ``core/groom_hold.py`` keeps it."""

    def is_held(self, need: GroomNeed) -> bool:
        """Whether the issue was handed to a person."""
        ...

    def failed(self, need: GroomNeed, error: str, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Count one failure."""
        ...

    def succeeded(self, need: GroomNeed) -> None:
        """Forget the issue's failures."""
        ...


@dataclass
class SkipTimedHolds:
    """The groomer's failure counter, which also skips an issue under a timed hold (issue #3955).

    It wraps the counter the groom round is handed as ``failures``, so the
    round passes a held issue and grooms the next one.
    """

    inner: FailureCounter
    trace: Path
    clock: Callable[[], datetime] = _now

    def is_held(self, need: GroomNeed) -> bool:
        """Whether the issue is held by the counter, or by a timed hold still standing."""
        if self.inner.is_held(need):
            return True
        item = need.issue.external_id.removeprefix("GH-").removeprefix("#")
        records = read_flow_records(self.trace, hold_and_move_on.EVENTS)
        return item in hold_and_move_on.active_holds(records, self.clock(), {item: need.issue.body})

    def failed(self, need: GroomNeed, error: str, emit: Callable[[str, dict[str, object]], None]) -> None:
        """Count one failure on the wrapped counter."""
        self.inner.failed(need, error, emit)

    def succeeded(self, need: GroomNeed) -> None:
        """Forget the issue's failures on the wrapped counter."""
        self.inner.succeeded(need)
