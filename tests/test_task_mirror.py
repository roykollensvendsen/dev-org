"""The loop's backlog mirror: whole tasks saved at each look, one change row per change (epic #4283).

Step 2 of docs/design/own-backlog.md. Each test builds a look of open issues
and runs the mirror against a store, checking that an unchanged issue adds no
change record, a changed one adds exactly one holding only the changed fields,
and an unreachable store is journaled once and never stops the look.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.loop_wiring import task_mirror
from dev_org.state import InMemoryStore
from dev_org.state.models import BacklogTask

if TYPE_CHECKING:
    from collections.abc import Mapping

DAY = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _issue(
    number: str,
    *,
    title: str = "A task",
    author: str = "owner",
    labels: tuple[str, ...] = (),
    **fields: object,
) -> BoardIssue:
    """One open issue as the loop reads it, with the fields the mirror needs."""
    return BoardIssue(
        external_id=number,
        title=title,
        author=author,
        labels=frozenset(labels),
        **fields,  # type: ignore[arg-type] - the extra BoardIssue fields the test sets
    )


def test_a_look_saves_each_issue_once() -> None:
    """After a look every open issue is a task, and an unchanged one adds no change row."""
    store = InMemoryStore()
    mirror = task_mirror.loop_mirror_backlog(store, at=lambda: DAY)
    issues = [_issue("1", title="First"), _issue("2", title="Second")]
    mirror(issues)
    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-1", "t-GH-2"]
    assert len(store.backlog_changes()) == 2  # one first save per new task
    mirror(issues)  # the same look again: nothing changed
    assert [task.id for task in store.all_backlog_tasks()] == ["t-GH-1", "t-GH-2"]
    assert len(store.backlog_changes()) == 2  # no new change record


def test_a_changed_issue_adds_one_change_record() -> None:
    """A change of text or labels between looks adds exactly one row with only the changed fields."""
    store = InMemoryStore()
    mirror = task_mirror.loop_mirror_backlog(store, at=lambda: DAY)
    mirror([_issue("1", body="before", labels=("slice",))])
    mirror([_issue("1", body="after", labels=("slice", "ready"))])
    changes = store.backlog_changes()
    assert len(changes) == 2
    assert changes[1].task_id == "t-GH-1"
    assert changes[1].changed == {"text": "after", "labels": ["ready", "slice"]}


def test_an_unreachable_store_never_stops_the_look() -> None:
    """A store that cannot be reached is journaled once, and the mirror never raises."""
    events: list[tuple[str, dict[str, object]]] = []
    mirror = task_mirror.loop_mirror_backlog(None, emit=lambda kind, payload: events.append((kind, payload)))
    mirror([_issue("1")])  # must not raise, and must not stop the look
    assert events == [("backlog.mirror_failed", {"reason": "the store is not reachable"})]


def test_a_store_that_raises_on_save_is_journaled_once() -> None:
    """A save that fails is journaled once; the mirror returns and the look goes on."""
    events: list[tuple[str, dict[str, object]]] = []

    message = "database down"

    class Broken:
        def save_backlog_task(self, *_args: object, **_kwargs: object) -> None:
            raise ConnectionError(message)

    journal = lambda kind, payload: events.append((kind, payload))  # noqa: E731
    mirror = task_mirror.loop_mirror_backlog(Broken(), emit=journal)
    mirror([_issue("1")])
    assert len(events) == 1
    assert events[0][0] == "backlog.mirror_failed"
    assert "error" in events[0][1]


def test_to_backlog_task_carries_the_whole_issue() -> None:
    """One issue becomes a task with its number, text, labels, author and dependencies."""
    deps: Mapping[str, str] = {"7": "open"}
    task = task_mirror.to_backlog_task(
        _issue("42", title="Keep the whole task", body="the body", labels=("slice",), dependencies=deps)
    )
    assert isinstance(task, BacklogTask)
    assert task.id == "t-GH-42"
    assert task.title == "Keep the whole task"
    assert task.text == "the body"
    assert task.status == "open"
    assert task.labels == ["slice"]
    assert task.dependencies == ["t-GH-7"]
    assert task.author == "owner"
    assert task.tracker_numbers == {"github": 42}
