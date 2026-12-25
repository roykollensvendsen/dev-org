"""The quality report's line on how the deliveries' self-reviews ended (issue #4282).

Each delivery writes ``delivery.self_review`` to the trace. This line counts
each outcome over the last 14 days, so the owner can decide after two weeks
whether every delivery should keep the round.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.core.delivery.self_review import EVENT, WINDOW_DAYS, outcome_counts

if TYPE_CHECKING:
    from pathlib import Path

_MARK = EVENT.encode()


def read_rounds(trace: Path) -> list[dict[str, object]]:
    """The trace's ``delivery.self_review`` events; none when the trace cannot be read."""
    try:
        handle = trace.open("rb")
    except OSError:
        return []
    with handle:
        return [event for event in (_parse(line) for line in handle if _MARK in line) if event]


def _parse(line: bytes) -> dict[str, object] | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def self_review_line(events: list[dict[str, object]], now: datetime) -> str:
    """``self-review 14d  nothing 3  fix 1 ...``: each outcome's count over the window."""
    counts = outcome_counts(events, now)
    shown = "  ".join(f"{outcome} {count}" for outcome, count in counts.items())
    return f"self-review {WINDOW_DAYS}d  {shown}"


def current_line(now: datetime | None = None) -> str:
    """The line for the rig's own trace, as ``dev-org quality`` prints it."""
    return self_review_line(read_rounds(service.CONFIG_DIR / "follow.jsonl"), now or datetime.now(UTC))
