"""Leftover-state reconciliation at loop start (t-GH-255, epic #198).

The orchestration loop must start clean: a crash or an abrupt stop can leave
behind a stale operation — an expired lock, a branch with no open PR, a
worktree with no live delivery, an engine process with no owner, or a stale
stop marker — that would confuse the next run. This module is the loop's
startup step: it lists that leftover state and repairs it, recording each
repair as an event (issue #198, operations-review runbook).

The operation knows only the :class:`Reconciler` contract, never a concrete
source (ADR-DEV-012: the core depends on contracts, not on concrete adapters).
Each leftover kind is one reconciler; choosing and wiring the real sources —
the store's reservations, the git worktrees and remote branches, the engine
processes, the stop marker — is the caller's job (the CLI). This keeps the
core engine-neutral and lets a dry run list every leftover without changing
anything.

One kind is not left by a crash: an attempt whose issue closed while it ran
(issue #2760). The merge pass runs the operation for that kind on every round,
because the work it wastes is going on now.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable

#: A recognized leftover kind. Kept as a module constant so reconcilers and
#: the loop name the same set and a typo cannot silently drop a kind.
KINDS: tuple[str, ...] = (
    "expired_lock",
    "branch_without_pr",
    "worktree_without_delivery",
    "engine_without_owner",
    "stale_stop_marker",
    "attempt_on_closed_issue",
)


@dataclass(frozen=True)
class Leftover:
    """One piece of leftover state a reconciler found, with its repair intent.

    ``kind`` is one of :data:`KINDS`; ``id`` is a stable, human-readable name
    for the leftover (a reservation id, a branch name, a worktree path, a
    process id, a marker path); ``detail`` is why it is stale, for the list.
    """

    kind: str
    id: str
    detail: str = ""


@runtime_checkable
class Reconciler(Protocol):
    """One leftover kind: list what is stale and repair one leftover."""

    kind: str

    def list_leftover(self) -> list[Leftover]:
        """Return every currently-stale leftover of this kind (read-only)."""
        ...

    def repair(self, leftover: Leftover) -> None:
        """Repair one stale leftover so it no longer blocks the loop."""
        ...


class ReconcileOperation:
    """List and repair leftover state at loop start, each repair an event.

    ``reconcilers`` are the wired sources, one per leftover kind. ``run``
    lists every leftover; in non-dry-run mode it also repairs each one. Every
    leftover found and every repair made is reported through ``on_event`` as a
    ``reconcile.<kind>.found`` / ``reconcile.<kind>.repaired`` event, so the
    startup cleanup sits on the same audit timeline as the loop's picks and
    deliveries (A28). A dry run lists without changing anything.
    """

    def __init__(
        self,
        *,
        reconcilers: list[Reconciler] | tuple[Reconciler, ...],
        on_event: Callable[[str, dict[str, object]], None] | None = None,
    ) -> None:
        """Bind the operation to its wired reconcilers and event sink."""
        self.reconcilers = list(reconcilers)
        self.on_event = on_event or _no_event

    def list_leftover(self) -> list[Leftover]:
        """Return every stale leftover across all wired kinds, in order.

        A source that fails (an unreachable store, a missing table, a git or
        ps command that cannot run) contributes nothing and does not stop the
        other kinds: reconcile is the loop's best-effort startup cleanup and
        must never fail a delivery. A broken source therefore shows as *no*
        leftover of its kind, matching the dry-run determinism rule (issue
        #254), rather than crashing the whole reconcile.
        """
        found: list[Leftover] = []
        for reconciler in self.reconcilers:
            try:
                found.extend(reconciler.list_leftover())
            except Exception:  # noqa: BLE001, S112 - a broken source is best-effort, never fatal
                continue
        return found

    def run(self, *, dry_run: bool = False) -> list[Leftover]:
        """List (and, unless dry_run, repair) every leftover; emit events.

        In dry-run mode nothing is changed: every leftover is listed and a
        ``reconcile.<kind>.found`` event is emitted for it, so the operator
        sees exactly what a real run would repair. Otherwise each leftover is
        repaired and a ``reconcile.<kind>.repaired`` event records it. Returns
        the leftovers that were listed (or repaired) this run.
        """
        found = self.list_leftover()
        for leftover in found:
            if dry_run:
                self._emit("found", leftover)
                continue
            self._repair(leftover)
            self._emit("repaired", leftover)
        return found

    def _repair(self, leftover: Leftover) -> None:
        """Repair one leftover through its own kind's reconciler.

        A kind with no wired reconciler is reported as such, not silently
        skipped: the leftover stays visible so the operator knows the loop
        could not repair it.
        """
        for reconciler in self.reconcilers:
            if reconciler.kind == leftover.kind:
                reconciler.repair(leftover)
                return
        self._emit("unhandled", leftover)

    def _emit(self, phase: str, leftover: Leftover) -> None:
        """Report one leftover through the event sink."""
        self.on_event(
            f"reconcile.{leftover.kind}.{phase}",
            {"id": leftover.id, "kind": leftover.kind, "detail": leftover.detail},
        )


def _no_event(event_type: str, payload: dict[str, object]) -> None:
    """Discard reconcile events when the caller supplied no audit sink."""
    del event_type, payload


__all__ = ["KINDS", "Leftover", "ReconcileOperation", "Reconciler"]
