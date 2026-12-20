"""The idle lane's writer for a standing proposal: carry it out on GitHub (issue #2147).

The core decides which issue and whether a proposal may be carried out
(:func:`dev_org.core.backlog_groom.apply_standing`,
:func:`dev_org.core.backlog_groom.groomed_issue`); this seam does the writing,
on the board the caller chose (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.backlog_groom import SplitProposalRefusedError, groomed_issue
from dev_org.core.labels import READY_LABEL
from dev_org.core.split import SplitError, carry_out_split

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.backlog_groom import GroomNeed
    from dev_org.core.board import BoardIssue
    from dev_org.core.split import SplitBoard
    from dev_org.gateway.github import GitHubAdapter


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


def carry_out_standing_split(board: SplitBoard, need: GroomNeed) -> bool:
    """Carry out the standing split as ``dev-org approve`` would; refused raises for a new proposal."""
    number = need.issue.external_id.removeprefix("GH-")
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


def standing_applier(board: Callable[[], GitHubAdapter]) -> Callable[[GroomNeed], bool]:
    """The ``apply`` callable the idle groom step carries, opening the board lazily."""

    def apply(need: GroomNeed) -> bool:
        if need.kind == "split":
            return carry_out_standing_split(board(), need)
        return apply_standing_section(board(), need, (need.issue,))

    return apply
