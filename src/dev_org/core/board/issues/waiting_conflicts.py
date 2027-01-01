"""Hand on a draft that waits on CI but conflicts with main (issue #2920).

GitHub runs no CI on a pull request that cannot merge. On 22 December the
draft PR #2905 came into conflict while it waited, and the round wrote
"waiting on CI" every minute until a person rebased it. This step runs just
before the ready-on-CI look: it gives such a draft to the merge pass's
conflict step, says so once for that head, and takes it off the waiting list.

The conflict step is a callable the caller wires in. The merge package
already depends on the waiting list, so an import here would close a cycle.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event that names a waiting draft in conflict, and the step it was handed to.
CONFLICT_EVENT = "delivery.waiting_draft_conflicts"


def hand_on_conflicts(
    gateway: object,
    emit: Callable[[str, dict[str, object]], None],
    hand_on: Callable[[str], str],
    register: ready_on_ci_round.WaitingDrafts,
) -> list[str]:
    """Hand on every waiting draft in conflict, once per head; the pull requests handed on now."""
    if not isinstance(gateway, ready_on_ci.PrHeads):
        return []
    handed = []
    for draft in register.all():
        if not register.conflict_handed(draft.pr, draft.head):
            if not ready_on_ci.in_conflict(gateway, draft):
                continue
            step = hand_on(draft.pr)
            register.keep_conflict(draft.pr, draft.head)
            emit(CONFLICT_EVENT, {"pr": draft.pr, "head": draft.head, "step": step})
            handed.append(draft.pr)
        register.drop(draft.pr)
    return handed


def handing_on(
    sweep: Callable[[], object],
    gateway: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
    hand_on: Callable[[str], str],
    register: ready_on_ci_round.WaitingDrafts | None = None,
) -> Callable[[], object]:
    """The loop's sweep, then the conflict step, so the ready-on-CI look never sees a draft in conflict."""

    def _sweep() -> object:
        swept = sweep()
        waiting = register or ready_on_ci_round.WAITING
        if waiting.all():
            hand_on_conflicts(gateway(), emit, hand_on, waiting)
        return swept

    return _sweep
