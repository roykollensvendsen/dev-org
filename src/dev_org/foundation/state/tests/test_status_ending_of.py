"""How the status overview reads one task's ending of today (issue #2547).

The ending is read in small steps; these tests pin each answer it gives and
keep the function under the quality limit of complexity ten.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timedelta
from typing import Literal

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.commands.status.gather import _ending_of
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore

NOW = datetime(2026, 12, 21, 12, 0).astimezone()
YESTERDAY = NOW - timedelta(days=1)
GATHER = (
    pathlib.Path(__file__).resolve().parents[5]
    / "src"
    / "dev_org"
    / "entries"
    / "commands"
    / "status"
    / "gather.py"
)


type Status = Literal["running", "waiting", "completed", "failed", "interrupted"]


def _store_with(
    status: Status, ended: datetime, *, partial: bool = False, merged: bool = False
) -> InMemoryStore:
    """One task with one older and one newest attempt, and the events asked for."""
    store = InMemoryStore()
    task = Task(id="task-1", organization_id="o", project_id="p", external_id="GH-1", title="t")
    store.save_task(task)
    older = Attempt(
        id="older", task_id=task.id, status="failed", started_at=ended - timedelta(hours=3), ended_at=ended
    )
    newest = Attempt(
        id="newest", task_id=task.id, status=status, started_at=ended - timedelta(hours=1), ended_at=ended
    )
    store.save_attempt(older)
    store.save_attempt(newest)
    if partial:
        store.append_event(_event(task.id, newest.id, "attempt.ended", {"outcome": "partial"}))
    if merged:
        # The attempt's own merge; a merge today that names no attempt comes from the trace (issue #6750).
        store.append_event(_event(task.id, newest.id, "pr.merged", {}))
    return store


def _event(task_id: str, attempt_id: str | None, kind: str, payload: dict[str, str]) -> Event:
    """One log event of the task at noon today."""
    return Event(
        id=f"event-{kind}",
        event_type=kind,
        organization_id="o",
        project_id="p",
        task_id=task_id,
        attempt_id=attempt_id,
        source="test",
        occurred_at=NOW,
        payload=payload,
    )


def _ending(store: InMemoryStore, *, is_open: bool) -> str | None:
    """The ending of the store's only task."""
    (task,) = store.all_tasks()
    return _ending_of(store, task.id, is_open, now=NOW)


def test_each_ending_of_today_reads_the_same() -> None:
    assert _ending(_store_with("running", NOW, merged=True), is_open=True) == "merged"
    assert _ending(_store_with("failed", NOW), is_open=True) == "failed"
    assert _ending(_store_with("completed", NOW, partial=True), is_open=False) == "partial"
    assert _ending(_store_with("completed", NOW), is_open=False) == "merged"
    assert _ending(_store_with("completed", NOW), is_open=True) is None
    assert _ending(_store_with("failed", YESTERDAY), is_open=False) is None
    assert _ending(_empty_task_store(), is_open=False) is None


def _empty_task_store() -> InMemoryStore:
    """A task that has no attempt yet."""
    store = InMemoryStore()
    store.save_task(Task(id="task-2", organization_id="o", project_id="p", external_id="GH-2", title="t"))
    return store


def test_ending_of_stays_under_complexity_ten() -> None:
    tree = ast.parse(GATHER.read_text(encoding="utf-8"))
    found = {
        node.name: complexity(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and node.name in {"_ending_of", "_newest_attempt", "_ended_partial"}
    }
    assert set(found) == {"_ending_of", "_newest_attempt", "_ended_partial"}
    assert max(found.values()) <= 10
