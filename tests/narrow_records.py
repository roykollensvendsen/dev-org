"""Test doubles that offer only the issue, attempt and event records (epic #2917).

The status, health and show commands read a few kinds of record, never the
whole store. These doubles keep their records in memory and offer nothing
else, so a reader that reached for another kind of record fails its test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Event, Task


class StatusOnly:
    """The operations the status overview reads and settles a dead attempt through."""

    def __init__(self) -> None:
        self._inner = InMemoryStore()

    def save_task(self, task: Task) -> None:
        """Keep a task; only the test's own setup calls it."""
        self._inner.save_task(task)

    def all_tasks(self) -> list[Task]:
        """Every kept task."""
        return self._inner.all_tasks()

    def save_attempt(self, attempt: Attempt) -> None:
        """Keep an attempt, replacing one with the same id."""
        self._inner.save_attempt(attempt)

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Every attempt kept for a task."""
        return self._inner.attempts_for_task(task_id)

    def append_event(self, event: Event) -> None:
        """Add an event to the log."""
        self._inner.append_event(event)

    def events_for_task(self, task_id: str) -> list[Event]:
        """Every event of a task."""
        return self._inner.events_for_task(task_id)

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Every event of one attempt."""
        return self._inner.events_for_attempt(attempt_id)


class IssueRecordsOnly(StatusOnly):
    """The task, attempt and event records in full, as ``show`` and ``health`` read them."""

    def get_task(self, task_id: str) -> Task | None:
        """The task with that id, or None."""
        return self._inner.get_task(task_id)

    def ready_tasks(self, project_id: str) -> list[Task]:
        """The ready tasks of a project."""
        return self._inner.ready_tasks(project_id)

    def get_attempt(self, attempt_id: str) -> Attempt | None:
        """The attempt with that id, or None."""
        return self._inner.get_attempt(attempt_id)

    def all_events(self) -> list[Event]:
        """Every event in the log."""
        return self._inner.all_events()

    def latest_seq(self) -> int:
        """The newest event's sequence number."""
        return self._inner.latest_seq()

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """The events after a sequence number, at most ``limit``."""
        return self._inner.events_after(after_seq, limit=limit)
