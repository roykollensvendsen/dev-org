"""Whether an attempt is still alive, and the ending written for one that died (GH-990).

An attempt counts as running only while the claim it took still holds and
its session still answers. One the store still calls running, past its claim
with nothing alive behind it, is written as ended, "died, no ending recorded",
the next time a view reads it.
"""

from __future__ import annotations

import contextlib
from datetime import timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state.models import Attempt, Event

if TYPE_CHECKING:
    from datetime import datetime

#: How long a delivery's claim holds: the durable lease's own lifetime, after
#: which the store lets another run take the issue over (issue #253).
CLAIM_TTL = timedelta(hours=1)
#: The ending written for an attempt that died without writing its own (GH-990).
DIED_NO_ENDING = "died, no ending recorded"


class SettlingRecords(Protocol):
    """The stored records an ending is written to: the attempt, and its event.

    Settling asks for these operations only, so a change to any other stored
    record does not reach it. The durable store already offers them.
    """

    def save_attempt(self, attempt: Attempt) -> None:
        """Persist an attempt, replacing any previous version of the same ID."""
        ...

    def append_event(self, event: Event) -> None:
        """Append an event to the append-only log."""
        ...


def attempt_claim_live(attempt: Attempt, now: datetime) -> bool:
    """Whether the claim an attempt took when it started still holds."""
    return now - attempt.started_at < CLAIM_TTL


def attempt_answers(events: list[Event], now: datetime) -> bool:
    """Whether an attempt's session still answers, read from its own events.

    A session answers while its newest lifecycle marker opened it and nothing
    closed it, and it gave a sign of life within one claim's lifetime. A session
    that wrote nothing for a whole claim is not answering.
    """
    opening = {"session.started", "loop.picked"}
    closing = {"session.ended", "loop.delivered", "loop.failed", "delivery.finished", "attempt.died"}
    markers = [event for event in events if event.event_type in opening | closing]
    if not markers:
        return False
    newest_marker = max(markers, key=lambda event: event.occurred_at)
    if newest_marker.event_type not in opening:
        return False
    newest = max(event.occurred_at for event in events)
    return now - newest < CLAIM_TTL


def attempt_running(attempt: Attempt, *, now: datetime, answers: bool) -> bool:
    """Whether an attempt counts as running: claim live and its session answers (GH-990)."""
    return attempt.status == "running" and attempt_claim_live(attempt, now) and answers


def settle_dead_attempt(store: SettlingRecords, attempt: Attempt, *, now: datetime, answers: bool) -> Attempt:
    """Write an attempt that died without an ending as ended, and return it.

    An attempt the store still calls running, past its claim and with nothing
    alive behind it, is ended as failed with the reason "died, no ending
    recorded". Any other attempt comes back unchanged. The write is
    best-effort: a read-only store still gets the ended copy back, so the view
    shows the truth even when it cannot record it.
    """
    if attempt.status != "running" or attempt_claim_live(attempt, now) or answers:
        return attempt
    ended = attempt.model_copy(update={"status": "failed", "ended_at": now})
    died = Event(
        id=f"ev-died-{attempt.id}",
        event_type="attempt.died",
        organization_id="o-1",
        project_id="p-1",
        task_id=attempt.task_id,
        attempt_id=attempt.id,
        source="dev-org",
        occurred_at=now,
        idempotency_key=f"died-{attempt.id}",
        payload={"reason": DIED_NO_ENDING, "started_at": attempt.started_at.isoformat()},
    )
    with contextlib.suppress(Exception):
        store.save_attempt(ended)
        store.append_event(died)
    return ended
