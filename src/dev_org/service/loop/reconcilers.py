"""Concrete leftover-state reconcilers for the loop's startup step (t-GH-255).

The core's :class:`ReconcileOperation` knows only the :class:`Reconciler`
contract; these are the concrete sources that wiring composes behind it (the
caller's job, per ADR-DEV-012). Each reconciler reads one kind of leftover
state and repairs it:

- expired locks (a time-limited reservation whose lease has passed);
- branches with no open PR (a delivery branch that never got a PR);
- worktrees with no live delivery (a git worktree not bound to a delivery);
- engine processes with no owner (a leftover process/session no delivery);
- a stale stop marker (a ``loop-stop`` marker that would stop the next loop);
- an attempt whose issue closed while its engine worked (issue #2760).

Every reconciler is a thin wrapper over an injected source, so tests run
deterministically without a live store, git, or process tree.
"""

from __future__ import annotations

import contextlib
import pathlib
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.loop.reconcile import Leftover, Reconciler
from dev_org.model.names.branches import is_delivery_branch

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Reservation, Task

Clock = Callable[[], datetime]


class LockRecords(Protocol):
    """The stored records the lock repair uses: tasks, attempts and reservations.

    The repair asks for these operations only, so a change to any other
    stored record does not reach it. This is the whole contract the repair
    takes: the issue (task), attempt and reservation records. Nothing else
    a store offers is used here.
    """

    def all_tasks(self) -> list[Task]:
        """Return every task in the store, in no guaranteed order."""
        ...

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        ...

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        """Return the current reservation for an attempt, or None."""
        ...

    def discard_reservation(self, attempt_id: str) -> None:
        """Drop the reservation for an attempt (a lock nothing holds)."""
        ...


class NoLockRecords:
    """The lock records of an unreachable store: none, so nothing is cleared (issue #3847)."""

    def all_tasks(self) -> list[Task]:
        """Return no task: an unreachable store holds none."""
        return []

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return no attempt for any task."""
        del task_id
        return []

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        """Return no reservation for any attempt."""
        del attempt_id
        return None

    def discard_reservation(self, attempt_id: str) -> None:
        """Do nothing: there is no reservation to drop."""
        del attempt_id


class StoreLockReconciler(Reconciler):
    """Repair expired time-limited reservations (locks) from the store.

    A reservation is a durable lock (section 7.1, node_lease): time-limited
    ownership of an attempt. When it has passed its lease expiry it no longer
    fences anything, so it is stale and safe to release. Repairing means
    telling the store the lock is gone, so a later worker is not refused by a
    lock nothing holds. ``store`` is a :class:`LockRecords` (issues, attempts
    and reservations only), and it and the clock are injected so tests set
    time without sleeping.
    """

    kind = "expired_lock"

    def __init__(self, *, store: LockRecords, clock: Clock, now: datetime | None = None) -> None:
        """Bind the reconciler to the store and the clock used to judge expiry."""
        self.store = store
        self.clock = clock
        self._now = now

    def _at(self) -> datetime:
        return self._now if self._now is not None else self.clock()

    def list_leftover(self) -> list[Leftover]:
        """Return every expired reservation in the store as leftover."""
        stale: list[Leftover] = []
        for task in self.store.all_tasks():
            for attempt in self.store.attempts_for_task(task.id):
                reservation = self.store.get_reservation(attempt.id)
                if reservation is not None and reservation.lease_expires_at < self._at():
                    stale.append(
                        Leftover(
                            kind=self.kind,
                            id=reservation.id,
                            detail=(
                                f"lock for attempt {attempt.id} expired at "
                                f"{reservation.lease_expires_at.isoformat()}"
                            ),
                        )
                    )
        return stale

    def repair(self, leftover: Leftover) -> None:
        """Discard the reservation that backs this stale lock."""
        for task in self.store.all_tasks():
            for attempt in self.store.attempts_for_task(task.id):
                reservation = self.store.get_reservation(attempt.id)
                if reservation is not None and reservation.id == leftover.id:
                    self.store.discard_reservation(attempt.id)
                    return


class BranchWithoutPrReconciler(Reconciler):
    """Repair delivery branches that have no open PR.

    ``branches`` lists the repo's delivery branches; ``has_pr`` says whether a
    branch already has an open PR (the durable A05 lease that marks an issue
    owned); ``discard`` is the repair — drop a branch that never grew a PR, so
    the loop does not keep seeing it as in-flight. Sources injected for tests.
    """

    kind = "branch_without_pr"

    def __init__(
        self,
        *,
        branches: Callable[[], list[str]],
        has_pr: Callable[[str], bool],
        discard: Callable[[str], None],
    ) -> None:
        """Bind the reconciler to the branch, PR-check, and discard sources."""
        self.branches = branches
        self.has_pr = has_pr
        self.discard = discard

    def list_leftover(self) -> list[Leftover]:
        """Return every dev-org delivery branch with no open PR.

        dev-org deletes only a branch its own naming made (GIT-R2): a branch
        that is not a delivery branch of the GIT-E8 pattern (a person's
        branch, or a reused generation-1 ``devorg-t-GH-<n>-fix`` form) is
        never listed and never discarded.
        """
        found: list[Leftover] = []
        for branch in self.branches():
            if not is_delivery_branch(branch):
                continue
            if not self.has_pr(branch):
                found.append(Leftover(kind=self.kind, id=branch, detail="no open PR"))
        return found

    def repair(self, leftover: Leftover) -> None:
        """Discard the orphaned branch."""
        self.discard(leftover.id)


class WorktreeWithoutDeliveryReconciler(Reconciler):
    """Repair git worktrees not bound to a live delivery.

    ``worktrees`` lists ``(path, branch)`` pairs; ``is_live`` decides whether a
    path belongs to a currently-live delivery; ``remove`` drops the worktree.
    A worktree whose delivery is gone is dead disk and confused state, so the
    startup step removes it.
    """

    kind = "worktree_without_delivery"

    def __init__(
        self,
        *,
        worktrees: Callable[[], list[tuple[str, str]]],
        is_live: Callable[[str], bool],
        remove: Callable[[str], None],
    ) -> None:
        """Bind the reconciler to the worktree list, liveness, and removal sources."""
        self.worktrees = worktrees
        self.is_live = is_live
        self.remove = remove

    def list_leftover(self) -> list[Leftover]:
        """Return every worktree not bound to a live delivery."""
        found: list[Leftover] = []
        for path, branch in self.worktrees():
            if not self.is_live(path):
                found.append(Leftover(kind=self.kind, id=path, detail=f"no live delivery (branch {branch})"))
        return found

    def repair(self, leftover: Leftover) -> None:
        """Remove the orphaned worktree."""
        self.remove(leftover.id)


class EngineWithoutOwnerReconciler(Reconciler):
    """Repair leftover engine processes with no owning delivery.

    ``processes`` lists the running engine process/session ids and their
    owner claim (an empty owner means owned by nothing); ``kill`` ends one.
    A process with no owner is dead weight from an interrupted run and is
    stopped so the next delivery is not blocked by it.
    """

    kind = "engine_without_owner"

    def __init__(
        self,
        *,
        processes: Callable[[], list[tuple[str, str]]],
        kill: Callable[[str], None],
    ) -> None:
        """Bind the reconciler to the process-listing and kill sources."""
        self.processes = processes
        self.kill = kill

    def list_leftover(self) -> list[Leftover]:
        """Return every engine process with no owning delivery."""
        found: list[Leftover] = []
        for process_id, owner in self.processes():
            if not owner:
                found.append(Leftover(kind=self.kind, id=process_id, detail="no owner"))
        return found

    def repair(self, leftover: Leftover) -> None:
        """Stop the ownerless engine process."""
        self.kill(leftover.id)


class StaleStopMarkerReconciler(Reconciler):
    """Repair a stale ``loop-stop`` marker so the next loop is not stopped.

    The loop-wide graceful-stop marker (issue #225) is consumed by the loop
    that handles it; one left behind by a crashed or killed loop would stop a
    fresh, intentional start. Repairing removes it. The marker path is
    injected for tests.
    """

    kind = "stale_stop_marker"

    def __init__(self, *, marker_path: str, exists: Callable[[str], bool] | None = None) -> None:
        """Bind the reconciler to the marker path (and an injectable existence check)."""
        self.marker_path = marker_path
        self._exists = exists or _path_exists

    def list_leftover(self) -> list[Leftover]:
        """Return the marker as leftover when it is present."""
        if self._exists(self.marker_path):
            return [Leftover(kind=self.kind, id=self.marker_path, detail="stale stop marker")]
        return []

    def repair(self, leftover: Leftover) -> None:
        """Remove the stale marker file."""
        with contextlib.suppress(OSError):
            pathlib.Path(leftover.id).unlink()


class AttemptOnClosedIssueReconciler(Reconciler):
    """End the work of an attempt whose issue has closed (BOARD-R42, issues #2760 and #3004).

    ``lanes`` are the running attempts, each with its issue's state, as the
    stall watch reads them; ``None`` means they could not be read, and then
    nothing is ended. ``processes`` finds one attempt's processes, its engine
    or its local checks, and ``kill`` ends one. The delivery then ends as after
    any engine that died, or at the ended check, and its commits stay on their
    branch. An attempt between those steps has no process to end; the next
    round looks again, so it is not listed.
    """

    kind = "attempt_on_closed_issue"

    def __init__(
        self,
        *,
        lanes: Sequence[Mapping[str, object]] | None,
        processes: Callable[[str], list[int]],
        kill: Callable[[int], None],
    ) -> None:
        """Bind the reconciler to one round's attempts and the process sources."""
        self.lanes = lanes or ()
        self.processes = processes
        self.kill = kill

    def list_leftover(self) -> list[Leftover]:
        """Return every attempt whose engine or checks still work on a closed issue."""
        closed = [lane for lane in self.lanes if str(lane.get("issue_state") or "").lower() == "closed"]
        return [
            Leftover(kind=self.kind, id=str(lane["attempt"]), detail=f"issue #{lane['issue']} is closed")
            for lane in closed
            if self.processes(str(lane["attempt"]))
        ]

    def repair(self, leftover: Leftover) -> None:
        """End the attempt's engine and check processes."""
        for process_id in self.processes(leftover.id):
            self.kill(process_id)


def _path_exists(path: str) -> bool:
    return pathlib.Path(path).exists()


__all__ = [
    "AttemptOnClosedIssueReconciler",
    "BranchWithoutPrReconciler",
    "EngineWithoutOwnerReconciler",
    "LockRecords",
    "NoLockRecords",
    "StaleStopMarkerReconciler",
    "StoreLockReconciler",
    "WorktreeWithoutDeliveryReconciler",
]
