"""Concrete leftover-state reconcilers for the loop's startup step (t-GH-255).

The core's :class:`ReconcileOperation` knows only the :class:`Reconciler`
contract; these are the concrete sources that wiring composes behind it (the
caller's job, per ADR-DEV-012). Each reconciler reads one kind of leftover
state and repairs it:

- expired locks (a time-limited reservation whose lease has passed);
- branches with no open PR (a delivery branch that never got a PR);
- worktrees with no live delivery (a git worktree not bound to a delivery);
- engine processes with no owner (a leftover process/session no delivery);
- a stale stop marker (a ``loop-stop`` marker that would stop the next loop).

Every reconciler is a thin wrapper over an injected source, so tests run
deterministically without a live store, git, or process tree.
"""

from __future__ import annotations

import contextlib
import pathlib
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery import is_delivery_branch
from dev_org.core.reconcile import Leftover, Reconciler

if TYPE_CHECKING:
    from dev_org.state.store import Store

Clock = Callable[[], datetime]


class StoreLockReconciler(Reconciler):
    """Repair expired time-limited reservations (locks) from the store.

    A reservation is a durable lock (section 7.1, node_lease): time-limited
    ownership of an attempt. When it has passed its lease expiry it no longer
    fences anything, so it is stale and safe to release. Repairing means
    telling the store the lock is gone, so a later worker is not refused by a
    lock nothing holds. The store and the clock are injected so tests set time
    without sleeping.
    """

    kind = "expired_lock"

    def __init__(self, *, store: Store, clock: Clock, now: datetime | None = None) -> None:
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


class ScratchWorkReconciler(Reconciler):
    """Repair leftover attempt scratch work folders with no live attempt.

    ``forks`` lists every leftover scratch folder and the byte size it
    occupies; ``live`` and ``clean`` decide whether removing one is safe —
    ``live`` is whether the attempt that made it still runs (its working
    folder is the cwd of a live process) and ``clean`` whether the scratch
    holds no uncommitted work (the attempt really ended). ``remove`` drops
    the folder. A scratch folder whose attempt is gone and holds nothing
    uncommitted is dead disk (t-GH-823: the shared ``/tmp`` filled to 9.3 GB
    on 14 December), so the startup step removes it; one still in use, or
    with real work, is left alone.
    """

    kind = "scratch_work"

    def __init__(
        self,
        *,
        forks: Callable[[], list[tuple[str, int]]],
        live: Callable[[str], bool],
        clean: Callable[[str], bool],
        remove: Callable[[str], int],
    ) -> None:
        """Bind the reconciler to the scratch-listing, liveness, and removal sources."""
        self.forks = forks
        self.live = live
        self.clean = clean
        self.remove = remove

    def list_leftover(self) -> list[Leftover]:
        """Return every scratch folder with no live attempt and no uncommitted work."""
        found: list[Leftover] = []
        for path, size in self.forks():
            if self.live(path):
                continue  # the attempt that made it still runs; never remove it
            if not self.clean(path):
                continue  # it holds uncommitted work; a person may need it
            found.append(
                Leftover(
                    kind=self.kind,
                    id=path,
                    detail=f"{_byte(size)} of scratch from a finished attempt",
                )
            )
        return found

    def repair(self, leftover: Leftover) -> None:
        """Remove the finished attempt's orphaned scratch folder."""
        self.remove(leftover.id)


#: Renaming the 1024-per-step factor and the unit table once so the formatter
#: reads as a unit table, not magic numbers (PLR2004).
_KIBI = 1024.0
_BYTE_UNITS = ("B", "KiB", "MiB", "GiB", "TiB")


def _byte(n: int) -> str:
    """One human-readable byte count (``3.4 GiB``)."""
    value = float(n)
    for unit in _BYTE_UNITS:
        if value < _KIBI or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= _KIBI
    return "unknown"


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


def _path_exists(path: str) -> bool:
    return pathlib.Path(path).exists()


__all__ = [
    "BranchWithoutPrReconciler",
    "EngineWithoutOwnerReconciler",
    "ScratchWorkReconciler",
    "StaleStopMarkerReconciler",
    "StoreLockReconciler",
    "WorktreeWithoutDeliveryReconciler",
]
