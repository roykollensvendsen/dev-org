"""Which engine sessions a trace still shows as running, lane by lane.

The night watch holds a loop restart while a delivery's engine session lives.
It used to read only the newest lifecycle marker in the trace, so with several
lanes the end of one delivery hid another that was still working: on 15
December at 19.46 the watch restarted the loop over the session of issue #957
(issue #1016). Each task's own newest marker now decides whether that task's
session is open, and the oldest open session is reported.

``live_engine_session_from_trace`` reads the tail of a trace file and names
that session. It lived in the delivery package until issue #4486; it needs
only this file, so the loop's start and stop no longer pull in the runner.
"""

from __future__ import annotations

import json
import os
import pathlib
from datetime import datetime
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


#: The trace event types that open and close a delivery session, for the night
#: watch's stuck-kill decision (issue #529). A session is live between an
#: *opening* marker (the engine session actually started, or the loop picked
#: and is about to start it) and a *closing* marker (the turn ended, or the
#: deliver loop finished or gave the issue up for later). ``loop.failed`` is a
#: close: after an exception propagated out of the loop the treated issue is
#: no longer in flight, so the loop is between sessions.
_SESSION_OPEN_MARKERS = frozenset({"session.started", "loop.picked"})
_SESSION_CLOSE_MARKERS = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})


def _trace_tail_bytes(path: pathlib.Path) -> str:
    """The tail of a trace file, enough past sessions to decide liveness."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 64 * 1024))
            return handle.read()
    except OSError:
        return ""


def _occurred_epoch(value: object) -> int:
    """A trace timestamp as a Unix epoch, or 0 when it cannot be parsed."""
    if not isinstance(value, str) or not value:
        return 0
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return 0


def live_engine_session_from_trace(trace: pathlib.Path | str) -> dict[str, object] | None:
    """The live engine session the trace records, or None when none is open.

    The night watch's stuck-kill decision (issue #529): a loop is *busy* when
    the trace's newest lifecycle marker opens a session (``session.started``,
    ``loop.picked``) that a later closing marker (``session.ended``,
    ``loop.delivered``, ``loop.failed``, ``delivery.finished``) has not put to
    rest. The engine can sit in one long model request without journaling
    progress for longer than the watch's stuck window, and it may run as a
    separate process the watch's process pattern misses; the trace — the
    engine's own recorded work — is therefore the authoritative signal. Only a
    loop the trace shows with *no* session at all is genuinely hung and safe to
    take down (issue #486).

    Returns None when no session is open (the loop is idle, or hung with
    nothing in flight) or the trace is unreadable/empty; the caller then falls
    back to its process guard. Otherwise returns the open session's task id,
    attempt id, start epoch, and opening marker, so the caller can log
    ``wait (live session N)`` and know *which* delivery is keeping the loop
    alive.
    """
    live = open_sessions(
        _trace_tail_bytes(pathlib.Path(trace)).splitlines(),
        open_markers=_SESSION_OPEN_MARKERS,
        close_markers=_SESSION_CLOSE_MARKERS,
        epoch_of=_occurred_epoch,
    )
    if not live:
        return None  # every task's newest marker closed its session, or there is none
    marker = live[0]  # the oldest open session, per task (issue #1016)
    return {
        "task_id": marker["task_id"],
        "attempt_id": marker["attempt_id"],
        "started_epoch": marker["occurred_epoch"],
        "marker": marker["event_type"],
    }
