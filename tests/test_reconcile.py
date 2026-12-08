"""Leftover-state reconciliation at loop start (t-GH-255).

The loop's startup step lists and repairs leftover state — expired locks,
branches with no open PR, worktrees with no live delivery, engine processes
with no owner, and a stale stop marker — records each repair as an event, and
offers a dry-run mode that lists without changing anything. The core
`ReconcileOperation` is proven here against deterministic reconciler doubles,
and the concrete reconcilers are exercised against in-memory sources.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.board_loop import BoardLoop
from dev_org.core.reconcile import KINDS, Leftover, ReconcileOperation
from dev_org.reconcilers import (
    BranchWithoutPrReconciler,
    EngineWithoutOwnerReconciler,
    StaleStopMarkerReconciler,
    StoreLockReconciler,
    WorktreeWithoutDeliveryReconciler,
)
from dev_org.state.models import Attempt, Reservation, Task
from dev_org.state.store import InMemoryStore


class DoubleReconciler:
    """A Reconciler double over fixed leftovers, recording repairs."""

    def __init__(self, kind: str, leftovers: list[Leftover]) -> None:
        """Bind the double to a kind and its (fixed) leftovers."""
        self.kind = kind
        self.leftovers = leftovers
        self.repaired: list[str] = []

    def list_leftover(self) -> list[Leftover]:
        return list(self.leftovers)

    def repair(self, leftover: Leftover) -> None:
        self.repaired.append(leftover.id)


def make_operation(
    kinds: tuple[str, ...] = ("expired_lock", "branch_without_pr"),
) -> tuple[ReconcileOperation, list[DoubleReconciler], list[tuple[str, dict[str, object]]]]:
    """An operation over one double per kind, with a recorded event sink."""
    events: list[tuple[str, dict[str, object]]] = []

    def on_event(event_type: str, payload: dict[str, object]) -> None:
        events.append((event_type, payload))

    reconcilers = [
        DoubleReconciler(kind, [Leftover(kind=kind, id=f"{kind}-1", detail="found")]) for kind in kinds
    ]
    operation = ReconcileOperation(reconcilers=reconcilers, on_event=on_event)
    return operation, reconcilers, events


# -- core operation: list, repair, events, dry-run ------------------------


def test_the_operation_lists_every_leftover_without_repairing():
    operation, reconcilers, _ = make_operation(kinds=("expired_lock",))
    leftover = Leftover(kind="expired_lock", id="lock-9", detail="expired")
    operation.reconcilers[0].leftovers = [leftover]

    found = operation.list_leftover()

    assert [item.id for item in found] == ["lock-9"]
    assert reconcilers[0].repaired == []  # listing is read-only


def test_a_failing_source_contributes_nothing_and_does_not_stop_other_kinds():
    """A broken source (unreachable store, missing table) is best-effort.

    The loop's startup reconcile must never fail a delivery: a reconciler
    whose ``list_leftover`` raises (a missing Postgres table, a git/ps
    command that cannot run) contributes no leftover of its kind and does
    not stop the survivors from being listed and repaired.
    """

    class BoomReconciler:
        kind = "expired_lock"
        _boom = "devorg_tasks table does not exist"
        _never = "a failed source never repairs"

        def list_leftover(self) -> list[Leftover]:
            raise RuntimeError(self._boom)

        def repair(self, leftover: Leftover) -> None:
            del leftover
            raise AssertionError(self._never)

    class HealthyReconciler:
        kind = "branch_without_pr"

        def __init__(self) -> None:
            self.leftovers = [Leftover(kind="branch_without_pr", id="devorg-t-GH-9", detail="no PR")]
            self.repaired: list[str] = []

        def list_leftover(self) -> list[Leftover]:
            return list(self.leftovers)

        def repair(self, leftover: Leftover) -> None:
            self.repaired.append(leftover.id)

    healthy = HealthyReconciler()
    operation = ReconcileOperation(reconcilers=[BoomReconciler(), healthy])

    found = operation.list_leftover()
    # The failed kind is absent rather than fatal; the healthy one survives.
    assert [item.id for item in found] == ["devorg-t-GH-9"]

    operation.run()
    assert healthy.repaired == ["devorg-t-GH-9"]


def test_run_repairs_each_leftover_and_emits_one_event_per_repair():
    operation, reconcilers, events = make_operation()
    operation.reconcilers[0].leftovers = [
        Leftover(kind="expired_lock", id="lock-1", detail="expired"),
        Leftover(kind="expired_lock", id="lock-2", detail="expired"),
    ]

    operation.run()

    assert reconcilers[0].repaired == ["lock-1", "lock-2"]
    kinds = [k for k, _ in events]
    assert kinds.count("reconcile.expired_lock.repaired") == 2
    assert "reconcile.expired_lock.found" not in kinds  # run describes repairs


def test_dry_run_lists_without_changing_anything():
    operation, reconcilers, events = make_operation(kinds=("expired_lock",))
    operation.reconcilers[0].leftovers = [Leftover(kind="expired_lock", id="lock-3", detail="expired")]

    operation.run(dry_run=True)

    assert reconcilers[0].repaired == []  # nothing repaired
    kinds = [k for k, _ in events]
    assert kinds == ["reconcile.expired_lock.found"]
    assert "reconcile.expired_lock.repaired" not in kinds


def test_run_reports_a_kind_with_no_wired_reconciler_as_unhandled():
    events: list[tuple[str, dict[str, object]]] = []
    operation = ReconcileOperation(reconcilers=[], on_event=lambda t, p: events.append((t, p)))
    # Add a leftover directly to a temporary reconciler whose repair is never
    # wired, then remove the reconciler to exercise the unhandled path.
    double = DoubleReconciler("expired_lock", [Leftover(kind="expired_lock", id="lock-u", detail="x")])
    leftover = double.leftovers[0]

    operation._repair(leftover)  # noqa: SLF001 - the unhandled-kind path

    kinds = [k for k, _ in events]
    assert kinds == ["reconcile.expired_lock.unhandled"]


def test_kinds_cover_the_whole_reconcile_surface():
    assert set(KINDS) == {
        "expired_lock",
        "branch_without_pr",
        "worktree_without_delivery",
        "engine_without_owner",
        "stale_stop_marker",
    }


def test_a_found_leftover_records_a_found_event_and_dry_run_keeps_it():
    operation, reconcilers, events = make_operation()
    operation.reconcilers[0].leftovers = [Leftover(kind="expired_lock", id="lock-4", detail="x")]

    operation.run(dry_run=True)

    assert events[0][0] == "reconcile.expired_lock.found"
    assert events[0][1]["id"] == "lock-4"
    assert reconcilers[0].repaired == []


# -- concrete reconcilers --------------------------------------------------


def test_store_lock_reconciler_lists_and_discards_expired_locks():
    store = InMemoryStore()
    now = datetime.now(UTC)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", external_id="1", title="one")
    attempt = Attempt(id="a-1", task_id="t-1")
    fresh = Reservation(
        id="r-fresh",
        attempt_id="a-1",
        worker_id="w",
        ownership_number=1,
        fencing_token="f",  # noqa: S106 - a test fake  # noqa: S106 - a test fake, not a credential
        lease_expires_at=now + timedelta(minutes=30),
    )
    stale = Reservation(
        id="r-stale",
        attempt_id="a-1",
        worker_id="w",
        ownership_number=2,
        fencing_token="f",  # noqa: S106 - a test fake, not a credential
        lease_expires_at=now - timedelta(minutes=1),
    )
    store.save_task(task)
    store.save_attempt(attempt)
    store.save_reservation(fresh)
    store.save_reservation(stale)

    reconciler = StoreLockReconciler(store=store, clock=lambda: now)
    # The store keeps the latest of the two by attempt id; give the stale one
    # its own attempt so both are visible.
    store.save_attempt(Attempt(id="a-2", task_id="t-1"))
    store.save_reservation(
        Reservation(
            id="r-stale",
            attempt_id="a-2",
            worker_id="w",
            ownership_number=2,
            fencing_token="f",  # noqa: S106 - a test fake, not a credential
            lease_expires_at=now - timedelta(minutes=1),
        )
    )

    leftovers = reconciler.list_leftover()
    names = {item.id for item in leftovers}
    assert "r-stale" in names
    assert "r-fresh" not in names

    for leftover in leftovers:
        reconciler.repair(leftover)
    assert store.get_reservation("a-2") is None  # the stale lock is gone


def test_branch_without_pr_reconciler_skips_live_branches_and_repairs_orphans():
    branches = ["devorg/1-cart-total-shipping", "devorg/2-empty-cart-message", "main"]
    prs = {"devorg/1-cart-total-shipping"}
    discarded: list[str] = []

    reconciler = BranchWithoutPrReconciler(
        branches=lambda: branches,
        has_pr=lambda b: b in prs,
        discard=discarded.append,
    )

    leftovers = reconciler.list_leftover()
    # GH-1 has a PR; main is not dev-org's delivery branch.
    assert [item.id for item in leftovers] == ["devorg/2-empty-cart-message"]
    for leftover in leftovers:
        reconciler.repair(leftover)
    assert discarded == ["devorg/2-empty-cart-message"]


def test_branch_without_pr_reconciler_never_touches_foreign_branches():
    """GIT-R2: a reused generation-1 form or a person's branch is never discarded.

    dev-org deletes only a delivery branch of the GIT-E8 pattern, so a branch
    dev-org did not name survives the clean-up no matter how orphaned it
    looks.
    """
    branches = ["devorg-t-GH-77-fix", "fix/13-decimals", "devorg/13-two-decimal-prices"]
    discarded: list[str] = []

    reconciler = BranchWithoutPrReconciler(
        branches=lambda: branches,
        has_pr=lambda _b: False,
        discard=discarded.append,
    )

    leftovers = reconciler.list_leftover()
    assert [item.id for item in leftovers] == ["devorg/13-two-decimal-prices"]
    reconciler.repair(leftovers[0])
    assert discarded == ["devorg/13-two-decimal-prices"]


def test_worktree_without_delivery_reconciler_removes_orphan_worktrees():
    worktrees = [("/wt/a", "devorg-t-GH-1-fix"), ("/wt/b", "devorg-t-GH-2-fix")]
    live = {"/wt/a"}
    removed: list[str] = []

    reconciler = WorktreeWithoutDeliveryReconciler(
        worktrees=lambda: worktrees,
        is_live=lambda p: p in live,
        remove=removed.append,
    )

    leftovers = reconciler.list_leftover()
    assert [item.id for item in leftovers] == ["/wt/b"]
    for leftover in leftovers:
        reconciler.repair(leftover)
    assert removed == ["/wt/b"]


def test_engine_without_owner_reconciler_kills_owned_by_nothing():
    processes = [("pid-1", "t-GH-1"), ("pid-2", "")]
    killed: list[str] = []

    reconciler = EngineWithoutOwnerReconciler(
        processes=lambda: processes,
        kill=killed.append,
    )

    leftovers = reconciler.list_leftover()
    assert [item.id for item in leftovers] == ["pid-2"]
    for leftover in leftovers:
        reconciler.repair(leftover)
    assert killed == ["pid-2"]


def test_stale_stop_marker_reconciler_lists_and_removes_the_marker(tmp_path):
    marker = tmp_path / "loop-stop"
    marker.write_text("", encoding="utf-8")

    reconciler = StaleStopMarkerReconciler(marker_path=str(marker), exists=lambda _p: marker.exists())
    left = reconciler.list_leftover()
    assert [item.kind for item in left] == ["stale_stop_marker"]
    for leftover in left:
        reconciler.repair(leftover)
    assert not marker.exists()  # the marker is gone


def test_a_fresh_stop_marker_is_not_leftover():
    reconciler = StaleStopMarkerReconciler(marker_path="/nonexistent/loop-stop", exists=lambda _p: False)
    assert reconciler.list_leftover() == []


# -- the loop runs reconcile once at start --------------------------------


def test_the_loop_runs_reconcile_once_before_the_first_cycle():
    calls: list[bool] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: "PR",
        reconcile=calls.append,
    )

    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    assert calls == [False]  # ran once, non-dry (the startup step)


def test_the_loop_passes_the_dry_run_flag_to_reconcile():
    calls: list[bool] = []
    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: "PR",
        reconcile=calls.append,
    )

    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0, dry_run=True)

    assert calls == [True]  # the dry-run flag reaches the startup step
