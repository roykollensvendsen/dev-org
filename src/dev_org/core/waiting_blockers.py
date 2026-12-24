"""Open issues that ``ready`` issues wait on but that no lane may take (issue #3606).

On 24 December seven ready issues waited for issue #3325 to merge, and
issue #3325 had no ``ready`` label, so the loop picked nothing for twenty
minutes and only logged "waits for #3325 to merge". A blocker is such an
issue: open, on the board, not labelled ``ready``, and named in the
``## Depends on`` of at least one ``ready`` issue. The groomer checks each
blocker, and the loop's ``loop.no_eligible`` event names them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from dev_org.core.board import BoardIssue


def _key(external_id: str) -> str:
    return external_id.removeprefix("GH-")


def _open_dependencies(issue: BoardIssue) -> list[str]:
    """The dependency numbers of a ``ready`` issue that are still open."""
    if READY_LABEL not in issue.labels:
        return []
    return [number for number, state in issue.dependencies.items() if state == "open"]


def waiting_on(issues: Iterable[BoardIssue]) -> dict[str, int]:
    """Each blocker's external id, and how many ``ready`` issues wait on it, in board order."""
    board = list(issues)
    unready = {
        _key(issue.external_id): issue.external_id for issue in board if READY_LABEL not in issue.labels
    }
    counts: dict[str, int] = {}
    for issue in board:
        for number in _open_dependencies(issue):
            blocker = unready.get(_key(number))
            if blocker is not None:
                counts[blocker] = counts.get(blocker, 0) + 1
    return counts


#: What the groom lane read before it labelled a blocker ``ready``: the ready
#: check passed with no failing reason. ``backlog.blocker_ready`` carries it,
#: and ``flow.relieved`` quotes it as its evidence (issue #3622).
MADE_READY_EVIDENCE: dict[str, object] = {"ready_check": "passed", "failing_reasons": []}


def no_eligible_payload(candidates: Sequence[BoardIssue]) -> dict[str, object]:
    """The ``loop.no_eligible`` event: the open issues, and each blocker with its waiting count."""
    blockers = [
        {"external_id": blocker, "waiting": count} for blocker, count in waiting_on(candidates).items()
    ]
    return {"open": [issue.external_id for issue in candidates], "blockers": blockers}
