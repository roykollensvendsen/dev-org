"""The stored tasks read as one graph with an order (epic #4283, step 3, t-GH-4295).

The whole tasks the store keeps (issue #4286) form one graph: each task a
node, each dependency an arrow. This module answers which tasks are open, what
comes first, and what each task waits for. These tests pin the three rules the
slice adds on top of the graph library: the open order and the per-task
waiting list, that delivered and closed tasks stay only as history, and that a
circle is refused while a dependency the store does not know still blocks work.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org.core.backlog_graph import (
    HISTORY_STATUSES,
    BacklogGraph,
    BacklogTaskReader,
    CircleError,
)
from dev_org.state.models import BacklogTask
from dev_org.state.store import InMemoryStore

if TYPE_CHECKING:
    from collections.abc import Iterable


def task(task_id: str, *, status: str = "open", depends: Iterable[str] = ()) -> BacklogTask:
    """One whole task with an ID, a status and the tasks it waits on."""
    return BacklogTask(
        id=task_id, title=task_id.upper(), author="t", status=status, dependencies=list(depends)
    )


def test_open_tasks_come_in_dependency_order() -> None:
    """Criterion 1: the graph gives the open tasks, each after all it waits on."""
    graph = BacklogGraph.of([task("a", depends=("b",)), task("b")])
    assert graph.order() == ("b", "a")


def test_each_task_reports_the_open_tasks_it_waits_for() -> None:
    """Criterion 1: for each task, the open tasks it waits for, in its own list's order."""
    graph = BacklogGraph.of([task("a", depends=("b", "c")), task("b"), task("c")])
    assert graph.waits_for("a") == ("b", "c")
    assert graph.waits_for("b") == ()


def test_it_reads_through_a_narrow_reader_never_the_whole_store() -> None:
    """Criterion 1: the store's narrow task contract is enough, not the whole ``Store``."""

    class FakeReader:
        """A reader that only lists whole tasks, as the narrow contract asks."""

        def all_backlog_tasks(self) -> list[BacklogTask]:
            return [task("a", depends=("b",)), task("b")]

    reader = FakeReader()
    assert isinstance(reader, BacklogTaskReader)
    graph = BacklogGraph.of(reader.all_backlog_tasks())
    assert graph.order() == ("b", "a")


def test_the_real_in_memory_store_offers_the_narrow_reader() -> None:
    """The store that keeps whole tasks satisfies the contract this graph reads."""
    store = InMemoryStore()
    store.save_backlog_task(task("a", depends=("b",)), by="t", at=datetime(2026, 12, 25, tzinfo=UTC))
    assert isinstance(store, BacklogTaskReader)


def test_a_delivered_or_closed_task_stays_in_the_graph_as_history() -> None:
    """Criterion 2: history stays a node, but order, waiting lists and counts leave it out."""
    graph = BacklogGraph.of(
        [task("a", depends=("b",)), task("b", status="closed"), task("c")]
    )
    assert "b" in graph.nodes
    assert graph.history() == ("b",)
    assert graph.open_tasks() == ("a", "c")
    assert "b" not in graph.order()
    assert set(graph.order()) == {"a", "c"}
    assert graph.waits_for("a") == ()
    assert len(graph.waits_for("a")) == 0


def test_a_delivered_task_between_does_not_hide_a_still_open_one() -> None:
    """A delivered blocker leaves the open tasks beyond it, so work never starts early."""
    graph = BacklogGraph.of(
        [task("a", depends=("b",)), task("b", status="closed", depends=("c",)), task("c")]
    )
    assert graph.waits_for("a") == ("c",)
    assert graph.order() == ("c", "a")


def test_both_delivered_and_closed_are_history() -> None:
    """Each terminal status the plan names marks a task as history."""
    assert "closed" in HISTORY_STATUSES
    assert "delivered" in HISTORY_STATUSES


def test_a_dependency_circle_is_refused_with_a_named_error() -> None:
    """Criterion 3: a circle raises ``CircleError`` that lists the tasks in it."""
    graph = BacklogGraph.of([task("a", depends=("b",)), task("b", depends=("a",))])
    with pytest.raises(CircleError) as refused:
        graph.order()
    assert "a" in str(refused.value)
    assert "b" in str(refused.value)
    assert "a" in refused.value.circle
    assert "b" in refused.value.circle


def test_a_dependency_on_a_task_the_store_does_not_know_counts_as_open() -> None:
    """Criterion 3: an unknown dependency is open, so work never starts early."""
    graph = BacklogGraph.of([task("a", depends=("unknown",))])
    assert graph.open_tasks() == ("a", "unknown")
    assert graph.order() == ("unknown", "a")
    assert graph.waits_for("a") == ("unknown",)
