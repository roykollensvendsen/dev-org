"""Release an issue whose delivery this run left no open pull request (issue #5186).

The loop keeps every issue it delivered in ``_started`` so it is not picked
twice while its pull request waits. On 27 December sixteen issues sat there
with no pull request at all: one delivery ended with an empty diff, another's
pull request was closed as partial. They waited for a loop restart while the
lanes stood idle. Here each such issue is released for a retry after the
usual hold, and one that ended that way twice in the run is parked instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.unpicked_reason import EMPTY_DELIVERIES_PARK

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from dev_org.core.board import BoardIssue


@dataclass
class WithoutPr:
    """What one look decided for the delivered issues the board shows without an open pull request."""

    released: list[BoardIssue] = field(default_factory=list)
    parked: list[BoardIssue] = field(default_factory=list)


def delivered_without_pr(
    issues: list[BoardIssue],
    *,
    started: Collection[str],
    running: Collection[str],
    failed: Mapping[str, int],
    empty: dict[str, int],
) -> WithoutPr:
    """Count each delivered issue the board shows with no open pull request, and sort it.

    An issue still running, one with a failed attempt (the failure accounting
    owns it) and one already parked here are left alone. ``empty`` is the run's
    count of such deliveries per issue, raised here once per delivery.
    """
    decided = WithoutPr()
    for issue in issues:
        key = issue.external_id
        if not _waits_for_nothing(issue, started, running, failed, empty):
            continue
        empty[key] = empty.get(key, 0) + 1
        target = decided.parked if empty[key] >= EMPTY_DELIVERIES_PARK else decided.released
        target.append(issue)
    return decided


def _waits_for_nothing(
    issue: BoardIssue,
    started: Collection[str],
    running: Collection[str],
    failed: Mapping[str, int],
    empty: Mapping[str, int],
) -> bool:
    """Whether a delivered issue waits in ``_started`` for a pull request the board does not show."""
    key = issue.external_id
    if key not in started or key in running or key in failed or issue.has_open_pr:
        return False
    return empty.get(key, 0) < EMPTY_DELIVERIES_PARK


__all__ = ["WithoutPr", "delivered_without_pr"]
