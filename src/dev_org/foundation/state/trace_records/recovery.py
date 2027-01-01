"""The in-memory store the follow recovery fallback loads a delivery's trace into.

Following a delivery reads only its issues, its attempts and its events; the
view that falls back on the temporary trace needs exactly those three kinds of
record and nothing else. This store keeps only them, so the follow folder never
reaches for the whole record store (epic #2917). It holds what the recovery
path wrote from the trace and loses it when the process ends, which is exactly
what the view that shows the temporary copy intends.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Event, Task


@dataclasses.dataclass
class RecoveryStore:
    """Only the issues, attempts and events one delivery's trace carries.

    It is a small in-memory store on purpose: the recovery fallback never
    needs the reservations, sessions, waits or knowledge a full store keeps.
    Every read here is consistent within a call because nothing is concurrent.
    """

    tasks: dict[str, Task] = dataclasses.field(default_factory=dict)
    attempts: dict[str, Attempt] = dataclasses.field(default_factory=dict)
    events: list[Event] = dataclasses.field(default_factory=list)

    def get_task(self, task_id: str) -> Task | None:
        """The issue with that id, or None."""
        return self.tasks.get(task_id)

    def save_task(self, task: Task) -> None:
        """Keep an issue under its id."""
        self.tasks[task.id] = task

    def all_tasks(self) -> list[Task]:
        """Every kept issue, in no guaranteed order."""
        return list(self.tasks.values())

    def ready_tasks(self, project_id: str) -> list[Task]:
        """The kept issues of a project that are ready, most urgent first."""
        ready = [t for t in self.tasks.values() if t.project_id == project_id and t.status == "Ready"]
        ready.sort(key=lambda t: ({"P0": 0, "P1": 1, "P2": 2}.get(t.priority, 3), t.created_at))
        return ready

    def get_attempt(self, attempt_id: str) -> Attempt | None:
        """The attempt with that id, or None."""
        return self.attempts.get(attempt_id)

    def save_attempt(self, attempt: Attempt) -> None:
        """Keep an attempt under its id."""
        self.attempts[attempt.id] = attempt

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Every attempt kept for an issue, in the order they were saved."""
        return [a for a in self.attempts.values() if a.task_id == task_id]

    def append_event(self, event: Event) -> None:
        """Add an event to the log."""
        self.events.append(event)

    def all_events(self) -> list[Event]:
        """Every kept event, oldest first."""
        return list(self.events)

    def events_for_task(self, task_id: str) -> list[Event]:
        """Every event kept for an issue, in order."""
        return [e for e in self.events if e.task_id == task_id]

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Every event kept for one attempt's run, in order."""
        return [e for e in self.events if e.attempt_id == attempt_id]

    def latest_seq(self) -> int:
        """The highest event sequence so far: the 1-based insertion order."""
        return len(self.events)

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """Events appended after ``after_seq``, oldest first, at most ``limit``."""
        return [e for i, e in enumerate(self.events) if i + 1 > after_seq][:limit]
