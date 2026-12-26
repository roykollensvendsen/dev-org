"""The look's open issues saved as whole backlog tasks (own-backlog step 2, issue #4286).

Each look mirrors the issues the loop read into a store as ``BacklogTask``
records; an unchanged issue adds no change row, a changed one adds exactly one,
and an unreachable store writes one journal record and never stops the look.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue
from dev_org.loop_wiring.task_mirror import as_backlog_task, mirror_look
from dev_org.state import InMemoryStore

if TYPE_CHECKING:
    from dev_org.state.store import BacklogStore

DAY = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
NEXT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _issue(
    number: str,
    title: str,
    labels: frozenset[str],
    body: str,
    dependencies: dict[str, str] | None = None,
) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=title,
        labels=labels,
        body=body,
        dependencies=dependencies or {},
    )


def test_a_look_saves_each_issue_once() -> None:
    """Every open issue the loop read is a stored task; an unchanged look adds no change row."""
    store: BacklogStore = InMemoryStore()
    issues = [
        _issue("1", "One", frozenset({"ready"}), "body one"),
        _issue("2", "Two", frozenset(), "body two"),
    ]

    returned = mirror_look(issues, store=store, by="owner", at=DAY)

    assert returned == issues  # the look gets its issues back, untouched
    tasks = store.all_backlog_tasks()
    assert [task.id for task in tasks] == ["1", "2"]
    assert {task.title for task in tasks} == {"One", "Two"}
    assert len(store.backlog_changes()) == len(issues)  # the first save of each task

    mirror_look(issues, store=store, by="owner", at=NEXT)  # the next look, nothing changed
    assert len(store.backlog_changes()) == len(issues)  # no new change record


def test_a_changed_issue_adds_one_change_record() -> None:
    """When text or labels change between looks, exactly one change row holds only those fields."""
    store: BacklogStore = InMemoryStore()
    original = _issue("1", "One", frozenset({"ready"}), "body one")
    mirror_look([original], store=store, by="owner", at=DAY)
    assert len(store.backlog_changes()) == 1

    changed = _issue("1", "One", frozenset({"ready", "needs:split"}), "a rewritten body")
    mirror_look([changed], store=store, by="owner", at=NEXT)

    changes = store.backlog_changes()
    assert len(changes) == 2  # exactly one new row
    added = changes[-1]
    assert added.task_id == "1"
    assert added.changed_by == "owner"
    assert added.changed_at == NEXT
    assert set(added.changed) == {"text", "labels"}  # only the fields that changed
    assert added.changed["text"] == "a rewritten body"
    assert added.changed["labels"] == ["needs:split", "ready"]


def test_an_unreachable_store_never_stops_the_look() -> None:
    """A store that cannot be reached writes one journal record and the look goes on."""

    class Unreachable:
        def save_backlog_task(self, task, *, by, at):  # noqa: ARG002 - a stand-in that always fails
            message = "database is down"
            raise RuntimeError(message)

    events: list[tuple[str, dict[str, object]]] = []
    issues = [_issue("1", "One", frozenset(), "b1"), _issue("2", "Two", frozenset(), "b2")]

    returned = mirror_look(
        issues, store=Unreachable(), by="owner", at=DAY, on_event=lambda t, p: events.append((t, p))
    )

    assert returned == issues  # the look goes on
    assert events == [("backlog.store_unreachable", {"error": "database is down"})]  # one journal record


def test_as_backlog_task_keeps_a_stable_id_and_its_tracker_number() -> None:
    """The task's own ID is stable across looks, with its GitHub number alongside."""
    task = as_backlog_task(_issue("42", "Fix it", frozenset({"prio:2", "ready"}), "body"), author="owner")
    assert task.id == "42"
    assert task.tracker_numbers == {"github": 42}
    assert task.status == "open"
    assert task.labels == ["prio:2", "ready"]  # sorted, so a reorder never reads as a change
    assert task.author == "owner"
