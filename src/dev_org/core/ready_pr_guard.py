"""A delivery never restarts a branch that a ready pull request holds (issue #1116).

On 16 December the loop picked issue #1110 while its ready PR #1112 was open,
kept the branch's work aside and restarted the delivery from main on the same
branch. Before a delivery throws a branch's work away to start again from
main, it asks GitHub whether an open, non-draft pull request is on that
branch, and stops when one is.

This module is pure policy over a contract: it asks the gateway only for its
open pull requests, never how the gateway reads them (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping, Sequence

    from dev_org.core.board import BoardIssue

#: The ``delivery.ended`` reason when a ready pull request holds the branch.
READY_PR_HOLDS_BRANCH = "a ready PR already holds this branch"


@runtime_checkable
class OpenPrList(Protocol):
    """What the guard needs from the gateway: the open pull requests."""

    def list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Open pull requests, each with ``branch`` and ``draft``."""
        ...


def ready_pr_on_branch(gateway: object, *, branch: str) -> str | None:
    """The number of an open, non-draft pull request on ``branch``, or None.

    None too when the gateway cannot list pull requests or the read fails:
    the guard then leaves the delivery as it was before.
    """
    if not isinstance(gateway, OpenPrList):
        return None
    try:
        prs = gateway.list_open_prs()
    except OSError, RuntimeError, ValueError:
        return None
    for pr in prs:
        if str(pr.get("branch") or "") == branch and not pr.get("draft"):
            return str(pr.get("number") or "") or "?"
    return None


def holds_ready_pr[T](issue: BoardIssue, answered: MutableMapping[str, T]) -> bool:
    """Whether a ready pull request holds the issue, forgetting any release for it.

    The sent-back step asks this before it releases an issue (issue #1489). On
    18 December each new loop run met the unanswered conflict send-back on
    ready PR #1187, cleared issue #282's pull-request flags and picked it again,
    only for the delivery to stop on :data:`READY_PR_HOLDS_BRANCH`. A release
    remembered from before the pull request turned ready is dropped too.
    """
    if not issue.has_ready_pr:
        return False
    answered.pop(issue.external_id, None)
    return True


def ready_withheld(pr: str, state: str, *, conflict: bool) -> str:
    """Why a send-back on ready pull request ``pr`` does not release its issue for a pick.

    A conflict with main is held too (issue #1648): the delivery rebases first,
    meets the conflict and stops on :data:`READY_PR_HOLDS_BRANCH`, so a pick
    could only end at once, as issue #1550's three picks with PR #1633 did.
    """
    if conflict:
        return f"PR #{pr} is ready and conflicts with main; a delivery would stop on it, so a person acts"
    return f"PR #{pr} is ready, so its {state.lower()} send-back waits for a person"
