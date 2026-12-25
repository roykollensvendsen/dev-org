"""A task change is recorded in the store first, then pushed to a tracker (epic #4283).

The three acceptance criteria of the slice: the stored change survives a
failed push, a failed push is retried on the next look until the tracker shows
the stored state (each attempt written to the trace), and a fake tracker ends
up holding the same state as the store after a failure and a retry. All three
run against an in-memory backlog store and a fake tracker; nothing here calls
GitHub.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.backlog import tracker_push
from dev_org.loop_wiring.merge_pass import _body_with_deps, _deps_in
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.state.store import BacklogStore

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
TRACKER = "github"


@pytest.fixture
def store() -> BacklogStore:
    """An empty in-memory backlog store for the fake-tracker tests."""
    return InMemoryStore()


class FakeTracker:
    """A tracker that keeps the copy it was last pushed, and can be told to refuse."""

    def __init__(self) -> None:
        self.copies: dict[str, dict[str, object]] = {}
        self.refuse = False
        self.pushed: list[str] = []

    def snapshot(self, task: BacklogTask) -> dict[str, object] | None:
        """The copy the tracker holds for a task, or None when it has none."""
        return self.copies.get(task.id)

    def push(self, task: BacklogTask) -> None:
        """Refuse, or store the task's owned fields as the tracker's copy."""
        if self.refuse:
            msg = f"tracker refuses {task.id}"
            raise RuntimeError(msg)
        self.copies[task.id] = {
            "status": task.status,
            "labels": list(task.labels),
            "dependencies": list(task.dependencies),
        }
        self.pushed.append(task.id)


def _task(task_id: str = "t-1", **fields: Any) -> BacklogTask:
    values: dict[str, object] = {
        "id": task_id,
        "title": f"Task {task_id}",
        "author": "owner",
        "tracker_numbers": {TRACKER: 42},
    }
    values.update(fields)
    return BacklogTask.model_validate(values)


def _trace() -> tuple[list[tuple[str, dict[str, object]]], Callable[[str, dict[str, object]], None]]:
    events: list[tuple[str, dict[str, object]]] = []

    def record(event_type: str, payload: dict[str, object]) -> None:
        events.append((event_type, payload))

    return events, record


def _stored(store: BacklogStore, task_id: str) -> BacklogTask:
    task = store.get_backlog_task(task_id)
    assert task is not None
    return task


def test_the_change_is_in_the_store_before_a_failed_push(store: BacklogStore) -> None:
    """AC1: a task's status change survives a push that fails (and is recorded first)."""
    store.save_backlog_task(_task(status="open"), by="owner", at=DAY)
    tracker = FakeTracker()
    tracker.refuse = True
    change = tracker_push.record_and_push(
        store, tracker, _task(status="closed"), by="agent-1", at=DAY
    )
    assert change is not None
    assert change.changed["status"] == "closed"
    assert tracker.copies == {}  # the push failed; nothing reached the tracker
    assert _stored(store, "t-1").status == "closed"  # but the store keeps the change


def test_a_stored_change_survives_a_labels_push_failure(store: BacklogStore) -> None:
    """AC1: the same for a labels change: the store is written before the tracker call."""
    store.save_backlog_task(_task(), by="owner", at=DAY)
    tracker = FakeTracker()
    tracker.refuse = True
    tracker_push.record_and_push(store, tracker, _task(labels=["ready"]), by="agent-1", at=DAY)
    assert _stored(store, "t-1").labels == ["ready"]
    assert tracker.copies == {}


def test_a_failed_push_is_retried_until_the_tracker_matches(store: BacklogStore) -> None:
    """AC2: a refused push is retried on the next look until the tracker shows the store."""
    store.save_backlog_task(_task(status="open"), by="owner", at=DAY)
    tracker = FakeTracker()
    tracker.refuse = True
    tracker_push.record_and_push(store, tracker, _task(status="closed"), by="agent-1", at=DAY)
    assert tracker.copies == {}

    tracker.refuse = False  # the next look finds the tracker differs and pushes again
    pushed = tracker_push.push_pending(store, tracker)
    assert pushed == ["t-1"]
    assert tracker.copies["t-1"] == {"status": "closed", "labels": [], "dependencies": []}
    # A further look pushes nothing: the tracker now shows the stored state.
    assert tracker_push.push_pending(store, tracker) == []
    assert tracker.pushed == ["t-1"]


def test_each_retry_is_recorded_in_the_trace(store: BacklogStore) -> None:
    """AC2: every push attempt, the failure and the retry, lands in the trace."""
    store.save_backlog_task(_task(), by="owner", at=DAY)
    tracker = FakeTracker()
    tracker.refuse = True
    events, record = _trace()
    tracker_push.record_and_push(
        store, tracker, _task(status="closed"), by="agent-1", at=DAY, on_event=record
    )
    assert [e for e, _p in events] == ["tracker_push.failed"]

    tracker.refuse = False
    tracker_push.push_pending(store, tracker, on_event=record)
    assert [e for e, _p in events] == ["tracker_push.failed", "tracker_push.sent"]


def test_the_tracker_holds_the_same_state_as_the_store_after_failure_and_retry(store: BacklogStore) -> None:
    """AC3: after a failure followed by a retry, the tracker shows what the store holds."""
    store.save_backlog_task(
        _task(labels=["state", "slice"], dependencies=["t-0"]), by="owner", at=DAY
    )
    tracker = FakeTracker()
    tracker.refuse = True
    tracker_push.record_and_push(
        store, tracker, _task(status="closed", labels=["state"], dependencies=["t-9"]), by="agent-1", at=DAY
    )
    tracker.refuse = False
    tracker_push.push_pending(store, tracker)
    stored = _stored(store, "t-1")
    hack = dict(tracker.copies["t-1"])
    assert hack["status"] == stored.status
    assert hack["labels"] == stored.labels
    assert hack["dependencies"] == stored.dependencies


def test_a_task_already_pushed_is_left_alone(store: BacklogStore) -> None:
    """A store and tracker that already agree push nothing, so a look is cheap."""
    store.save_backlog_task(_task(status="open"), by="owner", at=DAY)
    tracker = FakeTracker()
    tracker_push.record_and_push(store, tracker, _task(status="closed"), by="agent-1", at=DAY)
    assert tracker.pushed == ["t-1"]  # the change was pushed once
    tracker.pushed.clear()
    assert tracker_push.push_pending(store, tracker) == []
    assert tracker.pushed == []  # the next look finds nothing to push


def test_dependencies_round_trip_through_the_github_body() -> None:
    """A dependency written into the body's ``## Depends on`` reads back as the same list."""
    body = "# A task\n\n## Depends on\n\n- #4283\n- #4284\n"
    assert _deps_in(body) == ["4283", "4284"]
    rewritten = _body_with_deps(body, ["4285", "4286"])
    assert "# A task\n" in rewritten
    assert _deps_in(rewritten) == ["4285", "4286"]
    assert _deps_in(_body_with_deps("no section", ["4287"])) == ["4287"]
