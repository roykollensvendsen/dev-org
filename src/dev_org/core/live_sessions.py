"""Which engine sessions a trace still shows as running, lane by lane.

The night watch holds a loop restart while a delivery's engine session lives.
It used to read only the newest lifecycle marker in the trace, so with several
lanes the end of one delivery hid another that was still working: on 15
December at 19.46 the watch restarted the loop over the session of issue #957
(issue #1016). Each task's own newest marker now decides whether that task's
session is open, and the oldest open session is reported.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


def _record(raw: str) -> dict[str, object] | None:
    """The record on one trace line, or None for a line that holds no whole one.

    A crash or a write in progress can leave a half-written line; it must not
    stop the good lines around it from being read (issue #2688).
    """
    try:
        record = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return record if isinstance(record, dict) else None


def open_sessions(
    lines: Iterable[str],
    *,
    open_markers: frozenset[str],
    close_markers: frozenset[str],
    epoch_of: Callable[[object], int],
) -> list[dict[str, object]]:
    """Every session whose task's newest marker opens it, oldest first.

    A marker without a task id applies to every task seen so far, so a bare
    closing marker still closes everything before it, as the old reading did.
    """
    newest: dict[str, tuple[int, int, dict[str, object]]] = {}
    for line_no, raw in enumerate(lines):
        record = _record(raw)
        if record is None:
            continue
        event_type = record.get("event_type")
        if event_type not in open_markers and event_type not in close_markers:
            continue
        epoch = epoch_of(record.get("occurred_at"))
        task_id = str(record.get("task_id") or "")
        marker = {
            "event_type": event_type,
            "task_id": task_id,
            "attempt_id": str(record.get("attempt_id") or ""),
            "occurred_epoch": epoch,
        }
        for key in [task_id] if task_id else [*newest, ""]:
            seen = newest.get(key)
            if seen is None or (epoch, line_no) >= (seen[0], seen[1]):
                newest[key] = (epoch, line_no, {**marker, "task_id": key or task_id})
    live = [m for _e, _n, m in newest.values() if m["event_type"] in open_markers]
    live.sort(key=lambda m: int(str(m["occurred_epoch"])))
    return live
