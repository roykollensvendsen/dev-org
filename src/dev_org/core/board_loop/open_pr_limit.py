"""The open pull request limit: at the limit a free lane mends, never starts (issue #4671).

Each pull request left waiting falls further behind main and has to be redone.
So when the board holds ``open_pr_limit`` or more open, non-draft pull
requests, the loop takes no new issue: a lane only continues an issue whose
own pull request was sent back as behind, in conflict or red, and brings it
up to date or mends it. Below the limit the pick is unchanged (spec 8.5).
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.core.board import BoardIssue

#: How many open, non-draft pull requests the board may hold before lanes only mend.
DEFAULT_OPEN_PR_LIMIT = 12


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


def parse_open_pr_limit(text: str) -> int:
    """Read ``open_pr_limit`` from the settings' ``[flow]`` table; absent keeps the default.

    A value that is not a whole number of at least one raises ``ValueError``.
    """
    flow = tomllib.loads(text).get("flow")
    if not isinstance(flow, dict):
        return DEFAULT_OPEN_PR_LIMIT
    value = flow.get("open_pr_limit", DEFAULT_OPEN_PR_LIMIT)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        message = f"[flow] open_pr_limit must be a whole number of at least 1, not {value!r}"
        raise ValueError(message)
    return value


__all__ = [
    "DEFAULT_OPEN_PR_LIMIT",
    "limit_reason",
    "limit_to_mending",
    "open_pr_count",
    "parse_open_pr_limit",
]
