"""dev-org's own stored tasks read as one graph with an order (issue #4295)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org.core.backlog_graph.graph import BacklogCircleError, BacklogGraph
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from dev_org.state.store import BacklogStore

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _task(task_id: str, *dependencies: str, status: str = "open") -> BacklogTask:
    return BacklogTask(
        id=task_id, title=f"Task {task_id}", author="owner", status=status, dependencies=list(dependencies)
    )


def _store(*tasks: BacklogTask) -> BacklogStore:
    store = InMemoryStore()
    for task in tasks:
        store.save_backlog_task(task, by="owner", at=DAY)
    return store


def test_the_stored_tasks_come_in_dependency_order_with_what_each_waits_for() -> None:
    """Read through the narrow backlog contract: each open task comes after what it waits for."""
    store = _store(_task("t-3", "t-2"), _task("t-1"), _task("t-2", "t-1"), _task("t-4", "t-1", "t-3"))
    graph = BacklogGraph.read(store)
    order = graph.order()
    assert order == ("t-1", "t-2", "t-3", "t-4")
    assert graph.waits_for("t-4") == ("t-1", "t-3")
    assert graph.waits_for("t-1") == ()
    assert graph.ready() == ("t-1",)
    assert graph.waiting() == ("t-2", "t-3", "t-4")
    assert graph.waiting_on("t-1") == 3


def _with_history() -> BacklogGraph:
    return BacklogGraph.of(
        [
            _task("t-1", status="delivered"),
            _task("t-2", "t-1"),
            _task("t-3", "t-2", status="closed"),
            _task("t-4", "t-3"),
        ]
    )


def test_a_delivered_or_closed_task_stays_in_the_graph_as_history() -> None:
    """A done task keeps its node and its arrows."""
    graph = _with_history()
    assert graph.history() == ("t-1", "t-3")
    assert set(graph.tasks) == {"t-1", "t-2", "t-3", "t-4"}
    assert graph.whole.arrows["t-4"] == ("t-3",)


def test_a_delivered_or_closed_task_leaves_the_order_the_waiting_list_and_the_count() -> None:
    """History is left out of the order, of what waits, and of the count of what waits."""
    graph = _with_history()
    assert graph.order() == ("t-2", "t-4")
    assert graph.waits_for("t-4") == ()
    assert graph.waiting() == ()
    assert graph.ready() == ("t-2", "t-4")
    assert graph.waiting_on("t-2") == 0
    assert graph.waiting_on("t-1") == 0


def test_a_dependency_circle_is_refused_with_the_tasks_in_it() -> None:
    """A circle names its tasks, from the first back to it."""
    with pytest.raises(BacklogCircleError, match="t-1 -> t-2 -> t-3 -> t-1") as refused:
        BacklogGraph.of([_task("t-1", "t-2"), _task("t-2", "t-3"), _task("t-3", "t-1"), _task("t-4")])
    assert refused.value.circle == ("t-1", "t-2", "t-3", "t-1")


def test_a_dependency_on_a_task_the_store_does_not_know_counts_as_open() -> None:
    """An unknown task holds its dependants back and is never put in the order."""
    graph = BacklogGraph.read(_store(_task("t-1", "t-missing"), _task("t-2", "t-1")))
    assert graph.is_open("t-missing")
    assert graph.waits_for("t-1") == ("t-missing",)
    assert graph.ready() == ()
    assert graph.order() == ("t-1", "t-2")
    assert graph.waiting_on("t-missing") == 2
