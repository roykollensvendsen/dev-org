"""The idle lane's writer for a standing proposal: carry it out on GitHub (issue #2147).

The core decides which issue and whether a proposal may be carried out
(:func:`dev_org.model.backlog.backlog_groom.apply_standing`,
:func:`dev_org.model.backlog.backlog_groom.groomed_issue`); this seam does the writing,
on the board the caller chose (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.flow.flow.ready_blocker_relief import LabelBoard, ReadyMarks
from dev_org.core.plan.slices.split import SplitBoard, SplitError, carry_out_split, owner_asked_split
from dev_org.model.backlog.backlog_groom import KEPT_WHOLE_COMMENT, SplitProposalRefusedError, groomed_issue
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL, STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.backlog.backlog_groom import GroomNeed
    from dev_org.model.board.board import BoardIssue


class GroomBoard(Protocol):
    """The board surface applying a section needs."""

    def issue_comments(self, external_id: str) -> list[str]:
        """The issue's comment bodies in order."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update the issue's body."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...


class StandingBoard(GroomBoard, SplitBoard, LabelBoard, Protocol):
    """The board surface carrying out either kind of standing proposal needs (issue #3574)."""


class HoldBoard(Protocol):
    """The board surface handing an issue to a person needs (issue #3534)."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to the issue."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...


def carry_out_standing_split(board: SplitBoard, need: GroomNeed) -> bool:
    """Carry out the standing split as ``dev-org approve`` would; refused raises for a new proposal.

    A split the owner asked for is left to ``dev-org approve`` (BOARD-R49, issue #6736).
    """
    number = need.issue.external_id.removeprefix("GH-")
    if owner_asked_split(board.issue_comments(number)):
        return False
    try:
        carry_out_split(board, number, now=datetime.now(UTC), dry_run=True)
    except SplitError as error:
        raise SplitProposalRefusedError([str(error)]) from error
    result = carry_out_split(board, number, now=datetime.now(UTC))
    return result.status == "carried_out"


def apply_standing_section(board: GroomBoard, need: GroomNeed, issues: Sequence[BoardIssue]) -> bool:
    """Write the proposed sections into the issue and add ``ready``, when it then passes."""
    external_id = need.issue.external_id
    groomed = groomed_issue(need.issue, board.issue_comments(external_id), issues)
    if groomed is None:
        return False
    board.update_issue(external_id, {"body": groomed.body})
    board.add_issue_label(external_id, READY_LABEL)
    return True


def holder(board: Callable[[], HoldBoard]) -> Callable[[GroomNeed, str], None]:
    """The ``hold`` callable: ``stopped`` and the comment that says why (issues #3534, #4496)."""

    def hold(need: GroomNeed, comment: str) -> None:
        opened = board()
        opened.add_issue_comment(need.issue.external_id, comment)
        opened.add_issue_label(need.issue.external_id, STOPPED_LABEL)

    return hold


class WholeBoard(HoldBoard, Protocol):
    """The board surface keeping an issue whole needs: a comment and two labels (issue #4495)."""

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off the issue."""
        ...


def whole_keeper(board: Callable[[], WholeBoard]) -> Callable[[GroomNeed], None]:
    """The ``keep_whole`` callable: one comment, ``needs:split`` off and ``ready`` on (issue #4495)."""

    def keep_whole(need: GroomNeed) -> None:
        opened = board()
        external_id = need.issue.external_id
        opened.add_issue_comment(external_id, KEPT_WHOLE_COMMENT)
        opened.remove_issue_label(external_id, NEEDS_SPLIT_LABEL)
        opened.add_issue_label(external_id, READY_LABEL)

    return keep_whole


def standing_applier(board: Callable[[], StandingBoard]) -> Callable[[GroomNeed], bool]:
    """The ``apply`` callable the idle groom step carries, opening the board lazily.

    Its ``undo`` takes back a ``ready`` label it added to a blocker, and only that (issue #3681).
    """
    marks = ReadyMarks(board)

    def apply(need: GroomNeed) -> bool:
        if need.kind == "split":
            return carry_out_standing_split(board(), need)
        if need.kind == "ready":  # a blocker the core found passing the ready check (issue #3606)
            marks.mark(need.issue.external_id, already_ready=READY_LABEL in need.issue.labels)
            return True
        return apply_standing_section(board(), need, (need.issue,))

    apply.undo = marks.undo  # type: ignore[attr-defined]
    return apply
