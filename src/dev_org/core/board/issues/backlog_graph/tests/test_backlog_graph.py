"""dev-org's own stored tasks read as one graph with an order (issue #4295)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.board.issues.backlog_graph import issue_lookup
from dev_org.core.board.issues.backlog_graph.graph import BacklogCircleError, BacklogGraph, TaskList
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.foundation.state import InMemoryStore
from dev_org.foundation.state.models import BacklogTask

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _task(task_id: str, *dependencies: str, status: str = "open") -> BacklogTask:
    return BacklogTask(
        id=task_id, title=f"Task {task_id}", author="owner", status=status, dependencies=list(dependencies)
    )


def _store(*tasks: BacklogTask) -> InMemoryStore:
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


def test_criterion_one_reads_through_the_narrow_backlog_contract() -> None:
    """Criterion 1: building the graph takes the one-method task list, never the whole Store."""
    store: TaskList = _store(_task("t-2", "t-1"), _task("t-1"))
    graph = BacklogGraph.read(store)
    assert graph.order() == ("t-1", "t-2")
    assert graph.waits_for("t-2") == ("t-1",)


def test_criterion_one_gives_each_open_task_what_it_still_waits_for() -> None:
    """Criterion 1: the order and the per-task waiting list both answer the store's tasks."""
    graph = BacklogGraph.read(_store(_task("t-3", "t-1", "t-2"), _task("t-2", "t-1"), _task("t-1")))
    assert graph.order() == ("t-1", "t-2", "t-3")
    assert graph.waits_for("t-3") == ("t-1", "t-2")
    assert graph.waits_for("t-1") == ()
    assert graph.waiting() == ("t-2", "t-3")
    assert graph.ready() == ("t-1",)


def test_criterion_two_history_is_not_counted_as_waiting() -> None:
    """Criterion 2: a delivered or closed task stays but never blocks or is waited on."""
    graph = _with_history()
    assert graph.history() == ("t-1", "t-3")
    assert graph.order() == ("t-2", "t-4")
    assert graph.waiting() == ()
    assert graph.ready() == ("t-2", "t-4")
    assert graph.waiting_on("t-1") == 0
    assert graph.waiting_on("t-3") == 0


def test_criterion_three_a_circle_is_refused_and_names_each_task() -> None:
    """Criterion 3: the refused circle lists every task that waits on another in it."""
    with pytest.raises(BacklogCircleError, match="a -> b -> a") as refused:
        BacklogGraph.of([_task("a", "b"), _task("b", "a")])
    assert refused.value.circle == ("a", "b", "a")


class _OnlyTheTaskList:
    """A store that offers nothing but the list of every task."""

    def all_backlog_tasks(self) -> list[BacklogTask]:
        return [_task("t-2", "t-1"), _task("t-1")]


def test_the_backlog_graph_is_built_from_a_small_record_double() -> None:
    """Issue #5230: a double offering only the task list builds the graph, with no store behind it."""
    records: TaskList = _OnlyTheTaskList()
    graph = BacklogGraph.read(records)
    assert graph.order() == ("t-1", "t-2")
    assert graph.waits_for("t-2") == ("t-1",)


def test_criterion_three_a_circle_names_only_its_own_tasks_even_through_history() -> None:
    """Criterion 3: a task that waits on the circle is left out, and history in it is still refused."""
    tasks = [_task("t-0", "t-1"), _task("t-1", "t-2"), _task("t-2", "t-1", status="delivered"), _task("t-9")]
    with pytest.raises(BacklogCircleError) as refused:
        BacklogGraph.of(tasks)
    assert refused.value.circle == ("t-1", "t-2", "t-1")


def test_issue_5094_three_tasks_with_one_dependency_draw_the_same_graph() -> None:
    """Issue #5094: the fixed three tasks give the same order and waits through the store as directly."""
    tasks = (_task("t-3"), _task("t-2", "t-1"), _task("t-1"))
    read = BacklogGraph.read(_store(*tasks))
    direct = BacklogGraph.of(tasks)
    assert read.order() == direct.order() == ("t-1", "t-2", "t-3")
    assert [read.waits_for(t) for t in ("t-1", "t-2", "t-3")] == [(), ("t-1",), ()]
    assert read.ready() == direct.ready() == ("t-1", "t-3")


def test_the_backlog_graph_imports_nothing_from_the_record_store() -> None:
    """Issue #5230: no file of the backlog graph imports the record store, only its models."""
    folder = (
        Path(__file__).resolve().parents[7]
        / "src"
        / "dev_org"
        / "core"
        / "board"
        / "issues"
        / "backlog_graph"
    )
    sources = "".join(path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.py")))
    assert "dev_org.foundation.state.store" not in sources
    assert "dev_org.foundation.state.models" in sources


def test_the_quality_measure_lists_no_backlog_graph_file_as_taking_the_whole_store(tmp_path: Path) -> None:
    """Issue #5230: the ``whole_store`` measure of ``dev-org quality --json`` finds no backlog graph file."""
    root = Path(__file__).resolve().parents[7] / "src" / "dev_org"
    adapter = PythonAdapter()
    files = sorted((root / "core" / "board" / "issues" / "backlog_graph").glob("*.py"))
    assert quality_history.whole_store([adapter.read(root, path) for path in files]) == []
    wide = tmp_path / "dev_org" / "core" / "backlog_graph"
    wide.mkdir(parents=True)
    (wide / "wide.py").write_text("from dev_org.foundation.state import Store\n", encoding="utf-8")
    found = quality_history.whole_store([adapter.read(tmp_path / "dev_org", wide / "wide.py")])
    assert found == ["core/backlog_graph/wide.py"]


def test_issue_5266_a_closed_issue_is_found_by_its_tracker_number_as_history() -> None:
    """Issue #5266: a closed task stays findable by its number in the tracker, and an unknown one is None."""
    closed = _task("t-GH-7", status="closed").model_copy(update={"tracker_numbers": {"github": 7}})
    graph = BacklogGraph.of([closed, _task("t-GH-8")])
    found = issue_lookup.task_of_issue(graph, 7, tracker="github")
    assert found is not None
    assert (found.id, found.status) == ("t-GH-7", "closed")
    assert issue_lookup.task_of_issue(graph, 9, tracker="github") is None


def test_issue_5266_the_graph_was_last_filled_at_its_newest_change() -> None:
    """Issue #5266: the newest kept change says when the graph was last filled; none says never."""
    store = _store(_task("t-1"))
    store.save_backlog_task(_task("t-1", status="closed"), by="owner", at=DAY.replace(hour=15))
    assert issue_lookup.last_filled(store.backlog_changes()) == DAY.replace(hour=15)
    assert issue_lookup.last_filled([]) is None
