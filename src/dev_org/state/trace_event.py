"""One record of the loop's trace, turned into the event the durable log keeps.

It imports only the state models, so a module that writes or rebuilds events
from the trace need not reach the follow views (issue #4845).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from dev_org.state.models import Event
from dev_org.state.trace_file import EVENT_SCHEMA


def schema_of(record: dict[str, object]) -> str:
    """The record shape a trace line names; a line from before issue #5777 names none and is v1."""
    return str(record.get("schema") or EVENT_SCHEMA)


def event_from_trace(record: dict[str, object], *, task_id: str, attempt_id: str) -> Event:
    """The Event model for one trace record (schema dev-org.event.v1).

    The id is derived deterministically from the record's identity (event
    type, task, attempt, source, occurrence time), so re-reading the same
    trace yields the same id. That makes reconstruction idempotent (issue
    #154): a reconstruct re-append of an event already in the durable log is
    skipped by the stable primary key rather than created twice.
    """
    payload = record.get("payload")
    occurred = record.get("occurred_at")
    occurred_at = datetime.fromisoformat(str(occurred)) if occurred else datetime.now(UTC)
    identity = (
        f"{record.get('event_type')}|{task_id}|{attempt_id}|{record.get('source')}|{occurred_at.isoformat()}"
    )
    stable = hashlib.sha1(identity.encode(), usedforsecurity=False).hexdigest()[:12]
    return Event(
        id=f"ev-{stable}",
        event_type=str(record.get("event_type") or "task.progress"),
        organization_id="o-1",
        project_id="p-1",
        task_id=task_id,
        attempt_id=attempt_id,
        source=str(record.get("source") or "acp"),
        occurred_at=occurred_at,
        # The trace replays what happened; "recorded" is the event's own time,
        # not when this file was read, so staleness reflects real activity.
        recorded_at=occurred_at,
        payload=payload if isinstance(payload, dict) else {},
    )
