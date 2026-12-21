"""The live engine session a delivery trace records, for the night watch.

One job (issue #2316): the night watch and the loop's start-up must know
whether a delivery session is still open before they take a loop down. This
file reads the tail of the trace and names the open session, if any. It
moved out of the runner's ``__init__.py`` unchanged; the package re-exports
``live_engine_session_from_trace``, so ``dev_org.core.delivery`` still
offers it.
"""

from __future__ import annotations

import os
import pathlib
from datetime import datetime

from dev_org.core import live_sessions

#: The trace event types that open and close a delivery session, for the night
#: watch's stuck-kill decision (issue #529). A session is live between an
#: *opening* marker (the engine session actually started, or the loop picked
#: and is about to start it) and a *closing* marker (the turn ended, or the
#: deliver loop finished or gave the issue up for later). ``loop.failed`` is a
#: close: after an exception propagated out of the loop the treated issue is
#: no longer in flight, so the loop is between sessions.
_SESSION_OPEN_MARKERS = frozenset({"session.started", "loop.picked"})
_SESSION_CLOSE_MARKERS = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})
_SESSION_MARKERS = _SESSION_OPEN_MARKERS | _SESSION_CLOSE_MARKERS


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
    live = live_sessions.open_sessions(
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
