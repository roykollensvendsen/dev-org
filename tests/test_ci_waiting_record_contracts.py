"""Waiting for checks takes only the records it uses (issue #2934)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.merge.ci import ci_waiting
from dev_org.core.merge.ci.ci_waiting import CiWaiter
from dev_org.foundation.state.models import Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.lifecycle import READY, READY_FOR_REPROCESSING, WAITING, TaskLifecycle

if TYPE_CHECKING:
    from dev_org.foundation.state.models import CiWaitCondition, Event


class WaitsTasksAndEvents:
    """A store with the wait condition, task and event operations, and no others."""

    def __init__(self) -> None:
        self.waits: dict[str, CiWaitCondition] = {}
        self.tasks: dict[str, Task] = {}
        self.events: list[Event] = []

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        return self.waits.get(task_id)

    def save_wait_condition(self, condition: CiWaitCondition) -> None:
        self.waits[condition.task_id] = condition

    def get_task(self, task_id: str) -> Task | None:
        return self.tasks.get(task_id)

    def save_task(self, task: Task) -> None:
        self.tasks[task.id] = task

    def append_event(self, event: Event) -> None:
        self.events.append(event)


class ChecksReport:
    """A checks double that reports one state, and which check it was asked about."""

    def __init__(self, state: str) -> None:
        self.state = state

    def check_status(self, *, repo: str, sha: str, check_name: str) -> dict[str, object]:
        return {"state": self.state, "check": (repo, sha, check_name)}


def start_waiting(state: str) -> tuple[CiWaiter, WaitsTasksAndEvents, Task]:
    """A task waiting for a check, with the lifecycle on a store of its own."""
    records = WaitsTasksAndEvents()
    lifecycle = TaskLifecycle(InMemoryStore())
    waiter = CiWaiter(lifecycle=lifecycle, ci=ChecksReport(state), store=records)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="Fix the title", priority="P1")
    records.save_task(task)
    lifecycle.dispatch(task)
    waiter.wait_for_ci(task=task, repo="r", sha="s1", check_name="checks", next_action="merge")
    return waiter, records, task


def test_waiting_for_checks_needs_only_waits_tasks_and_events() -> None:
    waiter, records, task = start_waiting("success")
    assert task.status == WAITING
    assert records.waits["t-1"].sha == "s1"
    assert not records.waits["t-1"].resolved

    assert waiter.reconcile(task_id="t-1") == "success"

    assert records.waits["t-1"].resolved
    assert task.status == READY_FOR_REPROCESSING
    assert [event.payload["outcome"] for event in records.events] == ["ready_for_merge"]


def test_a_stuck_wait_needs_only_waits_tasks_and_events() -> None:
    waiter, records, task = start_waiting("failure")
    waiter.reconcile(task_id="t-1")
    waiter.wait_for_ci(task=task, repo="r", sha="s2", check_name="checks", next_action="merge")
    waiter.reconcile(task_id="t-1")

    assert records.waits["t-1"].stuck
    assert (records.tasks["t-1"].status, records.tasks["t-1"].priority) == (READY, "P2")
    assert [event.payload["outcome"] for event in records.events] == ["retry", "stuck"]


def test_the_waiter_does_not_take_the_whole_store() -> None:
    tree = ast.parse(Path(ci_waiting.__file__).read_text(encoding="utf-8"))
    plain = [node for node in ast.walk(tree) if isinstance(node, ast.Import)]
    chosen = [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    imported = {alias.name for node in plain for alias in node.names}
    imported |= {f"{node.module}.{alias.name}" for node in chosen for alias in node.names}
    assert "dev_org.foundation.state.models.CiWaitCondition" in imported  # the reading finds imports
    assert not {
        name
        for name in imported
        if name.startswith(("dev_org.foundation.state.store", "dev_org.foundation.state.Store"))
    }


def test_the_waiter_notes_name_its_small_contract() -> None:
    module = ci_waiting.__doc__ or ""
    records = ci_waiting.CiWaitRecords.__doc__ or ""
    waiter = CiWaiter.__doc__ or ""
    notes = " ".join(f"{module} {records} {waiter}".split())
    assert "Every ``Store``" not in notes
    assert "lives in the Store" not in notes
    assert "CiWaitRecords" in module
    assert "CiWaitRecords" in waiter
    assert "CI wait records and the issue (task) records" in " ".join(records.split())
