"""The whole answer to "why has this task not moved?", for each kind of task (issue #2796)."""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta
from typing import Any

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.board.loop import queue_insight
from dev_org.core.board.loop.queue_insight import QueueInsight
from dev_org.foundation.state.models import Attempt, CiWaitCondition, Event, Task
from dev_org.foundation.state.store import InMemoryStore

_CREATED = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
_REPORTED = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _store(status: str = "running", *, progress: bool = True) -> InMemoryStore:
    """A store holding one task with one attempt, which has reported progress or not."""
    store = InMemoryStore()
    store.save_task(
        Task(
            id="t-1",
            organization_id="o-1",
            project_id="p-1",
            title="fix the flaky test",
            priority="P1",
            created_at=_CREATED,
        )
    )
    store.save_attempt(
        Attempt.model_validate({"id": "a-1", "task_id": "t-1", "status": status, "started_at": _REPORTED})
    )
    if progress:
        store.append_event(
            Event(
                id="ev-1",
                event_type="task.progress",
                organization_id="o-1",
                project_id="p-1",
                task_id="t-1",
                attempt_id="a-1",
                source="acp",
                occurred_at=_REPORTED,
                recorded_at=_REPORTED,
                payload={"agent_reported": True, "text": "started the branch"},
            )
        )
    return store


def _wait_on_ci(store: InMemoryStore, *, resolved: bool = False) -> None:
    """Record that the task waits, or has finished waiting, on a CI check."""
    store.save_wait_condition(
        CiWaitCondition(
            id="w-1",
            task_id="t-1",
            repo="o/r",
            sha="abc123",
            check_name="tests",
            next_action="merge",
            resolved=resolved,
        )
    )


def _answer(store: InMemoryStore, *, minutes: int, task_id: str = "t-1") -> dict[str, Any]:
    """The answer given this many minutes after the last report."""
    return QueueInsight(store=store, now=_REPORTED + timedelta(minutes=minutes)).delay_reason(task_id)


def _expected(**changes: object) -> dict[str, Any]:
    """The whole answer for a running task with fresh progress, with these fields changed."""
    return {
        "task_id": "t-1",
        "title": "fix the flaky test",
        "found": True,
        "status": "running",
        "priority": "P1",
        "reason": "status is running; working on it; last verified progress started the branch",
        "in_state_seconds": 300,
        "stale": False,
        "stale_after_seconds": 1800,
        "wait": None,
        "sources": ["task.progress:ev-1"],
        "time_range": {
            "covered_from": "2026-12-01T08:00:00+00:00",
            "updated_at": "2026-12-01T09:00:00+00:00",
        },
        "missing_measurements": [],
        "last_verified_progress": "started the branch",
        "progress_is_agent_reported": True,
    } | changes


def test_an_unknown_task_is_reported_as_unknown() -> None:
    assert _answer(_store(), minutes=5, task_id="t-9") == {
        "task_id": "t-9",
        "found": False,
        "reason": "task is not known to the organization",
        "sources": [],
        "time_range": None,
        "missing_measurements": ["task"],
    }


def test_a_running_task_with_fresh_progress_is_being_worked_on() -> None:
    assert _answer(_store(), minutes=5) == _expected()


def test_a_running_task_with_stale_progress_lacks_a_recent_report() -> None:
    assert _answer(_store(), minutes=40) == _expected(
        reason="status is running; doing work, but its last verified progress is stale",
        in_state_seconds=2400,
        stale=True,
        missing_measurements=["recent verified progress"],
    )


def test_a_task_waiting_on_a_ci_check_names_the_check() -> None:
    store = _store("waiting")
    _wait_on_ci(store)
    assert _answer(store, minutes=5) == _expected(
        status="waiting",
        reason="status is waiting; waiting on CI check tests for sha abc123",
        wait={"check_name": "tests", "sha": "abc123"},
    )


def test_a_finished_ci_wait_is_left_out() -> None:
    store = _store()
    _wait_on_ci(store, resolved=True)
    assert _answer(store, minutes=5) == _expected()


def test_a_stale_task_that_never_reported_lacks_both_measurements_in_order() -> None:
    answer = _answer(_store(progress=False), minutes=40)
    assert answer["missing_measurements"] == ["recent verified progress", "verified progress"]


def test_a_fresh_task_that_never_reported_says_so() -> None:
    answer = _answer(_store(progress=False), minutes=5)
    assert answer["reason"] == "status is running; working on it; last verified progress not yet reported"
    assert answer["missing_measurements"] == ["verified progress"]


def test_a_waiting_task_that_never_reported_lacks_no_measurement() -> None:
    assert _answer(_store("waiting", progress=False), minutes=5)["missing_measurements"] == []


def test_no_function_explaining_a_delay_is_over_complexity_ten() -> None:
    """The reasons, the missing measurements and the CI wait each stay a function of their own."""
    tree = ast.parse(pathlib.Path(queue_insight.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"delay_reason", "_reasons", "_missing_measurements", "_pending_wait"} <= set(found)
    assert {name: score for name, score in found.items() if score > 10} == {}
