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

    #: Each task's newest marker, with the epoch it was written at.
    type _Newest = dict[str, tuple[int, dict[str, object]]]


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


def _note(newest: _Newest, record: dict[str, object], epoch: int) -> None:
    """Make this record the newest marker of every task it applies to.

    The lines come in the order they were written, so of two markers from the
    same second the later line wins.
    """
    task_id = str(record.get("task_id") or "")
    for key in [task_id] if task_id else [*newest, ""]:
        if key in newest and epoch < newest[key][0]:
            continue
        marker = {
            "event_type": record["event_type"],
            "task_id": key,
            "attempt_id": str(record.get("attempt_id") or ""),
            "occurred_epoch": epoch,
        }
        newest[key] = (epoch, marker)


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
    markers = open_markers | close_markers
    newest: _Newest = {}
    for raw in lines:
        record = _record(raw)
        if record is not None and record.get("event_type") in markers:
            _note(newest, record, epoch_of(record.get("occurred_at")))
    live = [seen for seen in newest.values() if seen[1]["event_type"] in open_markers]
    live.sort(key=lambda seen: seen[0])
    return [marker for _epoch, marker in live]
