"""The owner accepts an issue from outside by marking it ``ready`` (issue #6774).

An issue written by neither the owner nor dev-org waits in the inbox
(BOARD-R13, epic #4283). The board read marks it ``in_inbox``. The owner takes
it out of the inbox with the go every other slice gets: the ``ready`` label,
added by the owner and followed by no edit from anyone else. The look applies
this rule before it picks, so at the next look the issue is picked like any
other slice. A ``ready`` a stranger added accepts nothing.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.model.names.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.board.board import BoardIssue


def accepted_by_ready(issue: BoardIssue) -> bool:
    """Whether the owner's own ``ready`` takes this inbox issue out of the inbox."""
    if not issue.in_inbox or issue.edited_after_accept:
        return False
    if READY_LABEL not in issue.labels:
        return False
    return issue.ready_by_operator and not issue.edited_by_other


def accept_ready(issues: Iterable[BoardIssue]) -> list[BoardIssue]:
    """The board, with each inbox issue the owner marked ``ready`` out of the inbox."""
    return [replace(issue, in_inbox=False) if accepted_by_ready(issue) else issue for issue in issues]
