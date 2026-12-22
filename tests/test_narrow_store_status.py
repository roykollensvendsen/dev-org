"""The status and graph views, and settling a dead attempt, ask only for the records they use (issue #2956)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.attempts import settle
from dev_org.state.models import Attempt, Event

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


class _EndingsOnly:
    """A store with the two writes an ending needs, and no more."""

    def __init__(self) -> None:
        """Start with nothing stored."""
        self.attempts: dict[str, Attempt] = {}
        self.events: list[Event] = []

    def save_attempt(self, attempt: Attempt) -> None:
        """Keep the attempt, replacing an older version."""
        self.attempts[attempt.id] = attempt

    def append_event(self, event: Event) -> None:
        """Add the event to the log."""
        self.events.append(event)


def _attempt(number: int, *, started: timedelta) -> Attempt:
    """One running attempt at an issue, started that long before now."""
    return Attempt(id=f"a-{number}", task_id=f"t-GH-{number}", started_at=NOW - started)


def test_settling_a_dead_attempt_needs_only_attempts_and_events() -> None:
    """An attempt past its claim is stored as failed, with one event that says why."""
    store = _EndingsOnly()
    dead = _attempt(3, started=timedelta(hours=30))

    ended = settle.settle_dead_attempt(store, dead, now=NOW, answers=False)

    assert (ended.status, ended.ended_at) == ("failed", NOW)
    # A write that fails is passed over in silence, so look at what was stored.
    assert store.attempts == {"a-3": ended}
    assert [(e.event_type, e.attempt_id, e.payload["reason"]) for e in store.events] == [
        ("attempt.died", "a-3", settle.DIED_NO_ENDING)
    ]

    alive = _attempt(4, started=timedelta(minutes=10))
    assert settle.settle_dead_attempt(store, alive, now=NOW, answers=True) is alive
    assert list(store.attempts) == ["a-3"]
