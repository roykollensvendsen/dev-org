"""The open pull request limit: at the limit a free lane mends, never starts (issue #4671).

Each pull request left waiting falls further behind main and has to be redone.
So when the board holds ``open_pr_limit`` or more open, non-draft pull
requests, the loop takes no new issue: a lane only continues an issue whose
own pull request was sent back as behind, in conflict or red, and brings it
up to date or mends it. Below the limit the pick is unchanged (spec 8.5).

On 26 December the limit held 20 open pull requests while 6 of 8 lanes sat
idle: the ones standing still were red or in conflict, yet nothing had sent
them back (issue #4732). A :class:`StuckPr` names such a pull request, and
at the limit a free lane takes the oldest one as a mend of its own issue.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.model.board.board import BoardIssue

#: Why a pull request stands still: the three a free lane mends at the limit (issue #4732).
RED_CHECK = "red on a required check"
BEHIND_IN_CONFLICT = "behind main with a conflict"
RED_AFTER_RERUN = "red after its rerun"
#: The heading the mend's brief is put under in the issue's body.
MEND_HEADING = "## Open pull request to mend"


@dataclass(frozen=True)
class StuckPr:
    """An open, non-draft pull request that stands still, and the issue it delivers."""

    external_id: str  # the issue the pull request closes
    pr: str
    why: str  # one of RED_CHECK, BEHIND_IN_CONFLICT, RED_AFTER_RERUN
    opened_at: str = ""  # ISO 8601; the oldest is mended first


def _age_key(stuck: StuckPr) -> tuple[str, int]:
    """Oldest first: by when it opened, then by its number when that is unknown."""
    opened = stuck.opened_at or "~"
    return opened, int(stuck.pr) if stuck.pr.isdigit() else 0


def as_mend(issue: BoardIssue, stuck: StuckPr) -> BoardIssue:
    """The issue as the mend gets it: its own PR no longer holds it, and the body says what to fix."""
    note = f"{MEND_HEADING}\n\nPR #{stuck.pr} is {stuck.why}. Continue on its branch and bring it to green.\n"
    freed = replace(issue, has_open_pr=False, has_ready_pr=False, has_branch=False)
    return replace(freed, body=f"{issue.body.rstrip()}\n\n{note}", continues_own_pr=True)


def stuck_mends(issues: Iterable[BoardIssue], stuck: Iterable[StuckPr]) -> list[tuple[StuckPr, BoardIssue]]:
    """Each stuck pull request whose issue the board shows holding it, oldest first, with its mend."""
    holders = {issue.external_id: issue for issue in issues if issue.has_ready_pr}
    ordered = sorted((one for one in stuck if one.external_id in holders), key=_age_key)
    return [(one, as_mend(holders[one.external_id], one)) for one in ordered]


def not_taken_reason(stuck: StuckPr, cause: str) -> str:
    """The ``loop.skipped`` reason for a stuck pull request no lane took at the limit."""
    return f"PR #{stuck.pr} is {stuck.why}, but no lane took it: {cause}"


def open_pr_count(issues: Iterable[BoardIssue]) -> int:
    """How many issues an open, non-draft pull request holds on the board as read."""
    return sum(1 for issue in issues if issue.has_ready_pr)


def limit_reason(count: int, limit: int) -> str:
    """The reason each new issue waits at the limit, with the count the health line shows."""
    return f"open pull requests at the limit ({count} of {limit})"


def limit_to_mending(
    candidates: list[BoardIssue],
    count: int,
    limit: int,
    on_skip: Callable[[BoardIssue, str], None],
) -> list[BoardIssue]:
    """The candidates a lane may take: all below the limit, only mends at it.

    A mend is an issue that continues its own sent-back pull request. Every
    other candidate is left out, and each new one, holding no pull request
    yet, is named with :func:`limit_reason`; a holder keeps its own reason.
    """
    if count < limit:
        return candidates
    reason = limit_reason(count, limit)
    for issue in candidates:
        if not issue.continues_own_pr and not issue.has_open_pr:
            on_skip(issue, reason)
    return [issue for issue in candidates if issue.continues_own_pr]


__all__ = [
    "BEHIND_IN_CONFLICT",
    "MEND_HEADING",
    "RED_AFTER_RERUN",
    "RED_CHECK",
    "StuckPr",
    "as_mend",
    "limit_reason",
    "limit_to_mending",
    "not_taken_reason",
    "open_pr_count",
    "stuck_mends",
]
