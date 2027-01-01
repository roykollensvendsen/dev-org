"""How the deliveries' self-review rounds ended over the last two weeks (issue #4282).

Each delivery asks itself once whether its code could be simpler and writes
``delivery.self_review`` to the trace (:mod:`dev_org.core.delivery.steps.delivery.self_review`).
``dev-org quality`` prints how often each outcome occurred, so the owner can
decide after two weeks whether every delivery should keep the round.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Mapping

#: The trace event each round writes.
EVENT = "delivery.self_review"
#: The outcomes a round can end in, in the order the line shows them.
OUTCOMES = ("nothing", "fix", "fix_dropped", "cleanup", "cleanup_covered", "failed")
#: The days the line looks back over.
WINDOW_DAYS = 14


def outcome_counts(
    events: Iterable[Mapping[str, object]], now: datetime, days: int = WINDOW_DAYS
) -> dict[str, int]:
    """How often each outcome occurred in the ``delivery.self_review`` events of the last ``days``."""
    since = now - timedelta(days=days)
    counts = dict.fromkeys(OUTCOMES, 0)
    for event in events:
        if event.get("event_type") != EVENT or _when(event) < since:
            continue
        payload = event.get("payload")
        outcome = str(payload.get("outcome")) if isinstance(payload, dict) else ""
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def read_rounds(trace: pathlib.Path) -> list[dict[str, object]]:
    """The trace's ``delivery.self_review`` events; none when the trace cannot be read."""
    try:
        handle = trace.open("rb")
    except OSError:
        return []
    with handle:
        return [event for event in (_record(line) for line in handle if EVENT.encode() in line) if event]


def _record(line: bytes) -> dict[str, object] | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def outcome_line(events: Iterable[Mapping[str, object]], now: datetime) -> str:
    """``self-review 14d  nothing 3  fix 1 ...``: each outcome's count, as ``dev-org quality`` prints it."""
    shown = "  ".join(f"{outcome} {count}" for outcome, count in outcome_counts(events, now).items())
    return f"self-review {WINDOW_DAYS}d  {shown}"


def _when(event: Mapping[str, object]) -> datetime:
    try:
        return datetime.fromisoformat(str(event.get("occurred_at")))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
