"""The overviews of work, delay and flow ask only for the records they read (issue #2935).

Each test store below offers a few read operations and nothing else, so an
overview that reached for any other operation would fail with AttributeError.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.board.issues import work_view
from dev_org.core.board.issues.work_view import WorkView
from dev_org.core.board.loop import queue_insight
from dev_org.core.board.loop.queue_insight import QueueInsight
from dev_org.core.observe.flow.flow import FlowView
from dev_org.core.observe.flow.flow import events as flow_events
from dev_org.foundation.state.models import Attempt, CiWaitCondition, Event, Task
from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    from types import ModuleType

_START = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
_NOW = _START + timedelta(hours=2)


class _WorkOnly:
    """Offers the task, attempt and event reads of a full store, and nothing else."""

    def __init__(self, full: InMemoryStore) -> None:
        self._full = full

    def get_task(self, task_id: str) -> Task | None:
        return self._full.get_task(task_id)

    def all_tasks(self) -> list[Task]:
        return self._full.all_tasks()

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        return self._full.attempts_for_task(task_id)

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        return self._full.events_for_attempt(attempt_id)

    def events_for_task(self, task_id: str) -> list[Event]:
        return self._full.events_for_task(task_id)

    def all_events(self) -> list[Event]:
        return self._full.all_events()


class _WorkAndWaits(_WorkOnly):
    """Adds the wait conditions; still no reservations, sessions or knowledge."""

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        return self._full.get_wait_condition(task_id)


def _event(number: int, event_type: str, task_id: str, payload: dict[str, object]) -> Event:
    """One event of a task's attempt, a few minutes later for each number."""
    at = _START + timedelta(minutes=10 * number)
    return Event(
        id=f"ev-{number}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=f"a-{task_id}",
        source="acp",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def _full_store() -> InMemoryStore:
    """One delivered task, and one still waiting on a CI check."""
    store = InMemoryStore()
    for task_id, status in (("t-1", "completed"), ("t-2", "waiting")):
        store.save_task(
            Task(
                id=task_id,
                organization_id="o-1",
                project_id="p-1",
                title=f"task {task_id}",
                priority="P1",
                created_at=_START,
            )
        )
        store.save_attempt(
            Attempt.model_validate(
                {
                    "id": f"a-{task_id}",
                    "task_id": task_id,
                    "status": status,
                    "started_at": _START + timedelta(minutes=5),
                    "ended_at": _NOW if status == "completed" else None,
                }
            )
        )
    store.append_event(_event(1, "delivery.picked", "t-1", {}))
    store.append_event(_event(2, "task.progress", "t-1", {"agent_reported": True, "files_changed": 3}))
    store.append_event(_event(3, "pr.merged", "t-1", {}))
    store.append_event(_event(4, "task.progress", "t-2", {"agent_reported": True, "text": "opened it"}))
    store.append_event(_event(5, "task.waiting", "t-2", {"wait_condition": "ci:tests"}))
    store.save_wait_condition(
        CiWaitCondition(
            id="w-1", task_id="t-2", repo="o/r", sha="abc123", check_name="tests", next_action="merge"
        )
    )
    return store


def test_the_work_overview_needs_only_tasks_attempts_and_events() -> None:
    """The work overview answers the same without any other kind of record."""
    full = _full_store()
    expected = WorkView(store=full, now=_NOW)
    view = WorkView(store=_WorkOnly(full), now=_NOW)

    rows = view.snapshot()
    assert {row["task_id"] for row in rows} == {"t-1", "t-2"}
    assert rows == expected.snapshot()
    assert view.workload() == expected.workload()
    assert view.compare() == expected.compare()


def test_delay_and_flow_need_no_reservations_sessions_or_knowledge() -> None:
    """The delay explanation and the flow figures answer the same from fewer records."""
    full = _full_store()
    fewer = _WorkAndWaits(full)

    insight = QueueInsight(store=fewer, now=_NOW)
    answer = insight.delay_reason("t-2")
    assert answer["wait"] == {"check_name": "tests", "sha": "abc123"}
    for task_id in ("t-1", "t-2", "t-unknown"):
        assert insight.delay_reason(task_id) == QueueInsight(store=full, now=_NOW).delay_reason(task_id)

    flow, expected = FlowView(store=fewer, now=_NOW), FlowView(store=full, now=_NOW)
    report = flow.report()
    assert report["merged"] == 1
    assert report == expected.report()
    assert flow.stages(_START) == expected.stages(_START)


def _imported(module: ModuleType) -> set[str]:
    """Every module and name the source file imports, type-only imports included."""
    tree = ast.parse(pathlib.Path(str(module.__file__)).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_the_overviews_do_not_take_the_whole_store() -> None:
    """No overview file imports anything from the module that defines the whole store."""
    for module in (work_view, queue_insight, flow_events):
        imported = _imported(module)
        assert any(name.startswith("dev_org.foundation.state.models.") for name in imported)
        assert not {name for name in imported if name.startswith("dev_org.foundation.state.store")}
