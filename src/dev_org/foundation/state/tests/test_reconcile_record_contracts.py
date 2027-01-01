"""Clearing expired locks takes only the records it uses (issue #2937)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.foundation.state.models import Attempt, Reservation, Task
from dev_org.service.loop import reconcilers
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.reconcilers import StoreLockReconciler


class TasksAttemptsAndReservations:
    """A store with the task, attempt and reservation operations, and no others."""

    def __init__(self, leases: dict[str, datetime]) -> None:
        """One task, with one attempt and its lock for each lease."""
        self.tasks = [Task(id="t-1", organization_id="o-1", project_id="p-1", title="Fix the title")]
        self.attempts = [Attempt(id=attempt_id, task_id="t-1") for attempt_id in leases]
        self.reservations = {
            attempt_id: Reservation(
                id=f"lock-{attempt_id}",
                attempt_id=attempt_id,
                worker_id="w",
                ownership_number=1,
                fencing_token="f",  # noqa: S106 - a test fake, not a credential
                lease_expires_at=expires_at,
            )
            for attempt_id, expires_at in leases.items()
        }

    def all_tasks(self) -> list[Task]:
        return list(self.tasks)

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        return [attempt for attempt in self.attempts if attempt.task_id == task_id]

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        return self.reservations.get(attempt_id)

    def discard_reservation(self, attempt_id: str) -> None:
        self.reservations.pop(attempt_id, None)


def one_expired_and_one_live(now: datetime) -> TasksAttemptsAndReservations:
    """A store with one lock that ran out a minute ago and one with time left."""
    minute = timedelta(minutes=1)
    return TasksAttemptsAndReservations({"expired": now - minute, "live": now + 30 * minute})


def imported_names(source: str) -> set[str]:
    """Every name a source file imports, for running or for types only."""
    tree = ast.parse(source)
    plain = [node for node in ast.walk(tree) if isinstance(node, ast.Import)]
    chosen = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    names = {alias.name for node in plain for alias in node.names}
    return names | {f"{node.module}.{alias.name}" for node in chosen for alias in node.names}


def test_clearing_locks_needs_only_tasks_attempts_and_reservations() -> None:
    now = datetime.now(UTC)
    store = one_expired_and_one_live(now)
    repair = StoreLockReconciler(store=store, clock=lambda: now)

    found = repair.list_leftover()
    assert [leftover.id for leftover in found] == ["lock-expired"]

    repair.repair(found[0])
    assert set(store.reservations) == {"live"}
    assert repair.list_leftover() == []


def test_the_loop_sets_up_its_repairs_from_a_narrow_store() -> None:
    store = one_expired_and_one_live(datetime.now(UTC))

    with_store = merge_pass.compose_reconcilers(".", store)
    without_store = merge_pass.compose_reconcilers(".", None)

    kinds = [repair.kind for repair in with_store]
    assert kinds == [repair.kind for repair in without_store]
    assert kinds == [
        "expired_lock",
        "worktree_without_delivery",  # before branches: git keeps a checked-out branch (issue #5832)
        "branch_without_pr",
        "engine_without_owner",
        "stale_stop_marker",
    ]
    assert isinstance(with_store[0], StoreLockReconciler)
    assert without_store[0].list_leftover() == []
    # Stored expiry times carry a time zone, so the loop's own clock must too.
    assert [leftover.id for leftover in with_store[0].list_leftover()] == ["lock-expired"]


def test_the_lock_repair_does_not_take_the_whole_store() -> None:
    whole = {
        "dev_org.foundation.state.Store",
        "dev_org.foundation.state.store",
        "dev_org.foundation.state.store.Store",
    }
    repair = imported_names(Path(reconcilers.__file__).read_text(encoding="utf-8"))
    loop = imported_names(Path(merge_pass.__file__).read_text(encoding="utf-8"))

    assert "dev_org.foundation.state.models.Reservation" in repair  # the reading finds imports
    assert "dev_org.service.loop.reconcilers.LockRecords" in loop
    assert not whole & (repair | loop)


def test_the_lock_repair_notes_name_its_small_contract() -> None:
    records = " ".join((reconcilers.LockRecords.__doc__ or "").split())
    repair = " ".join((StoreLockReconciler.__doc__ or "").split())

    assert "Every ``Store``" not in f"{records} {repair}"
    assert "the issue (task), attempt and reservation records" in records
    assert "``store`` is a :class:`LockRecords`" in repair
