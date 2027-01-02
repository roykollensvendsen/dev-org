"""The follow command's live watch: its cursor, its refresh and its recovery.

A refresh reads the next bounded batch of the durable log after one reader's
cursor, prints its distinct steps, and falls back on the recovery trace with
a banner when the durable log is unreachable, empty or behind (t-GH-619).
"""

from __future__ import annotations

import contextvars
import dataclasses
import os
import sys
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol

import psycopg

from dev_org.core.board.issues.work_view import WorkView
from dev_org.foundation.state.trace_records.recovery import RecoveryStore
from dev_org.foundation.state.trace_records.trace import (
    TraceRecords,
    _parse_ts,
    has_records,
    iter_trace,
    load_trace,
)
from dev_org.foundation.support import text_fit
from dev_org.foundation.support.profile import hub_credentialed, require_hub_dsn
from dev_org.service import settings
from dev_org.service.journal.follow.context import ENDS, told_by
from dev_org.service.journal.follow.steps import (
    _collapse_steps,
    _fitted_lines,
    _read_note,
    _render_follow_lines,
)

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

    from dev_org.foundation.state.models import Event
    from dev_org.foundation.state.store import EventStore

#: How to read events from an open hub connection, read-only. The caller that
#: joins dev-org's parts sets it; follow knows only the event contract.
EVENT_LOG: Callable[[psycopg.Connection], EventStore] | None = None

#: The folder the follow cursors and the recovery trace live in; the tests
#: point it at their own folder.
CONFIG_DIR = settings.CONFIG_DIR


def _follow_default_reader() -> str:
    """A per-process reader id, so each shell/pane keeps its own cursor.

    The cursor is per-reader (#302): the tmux pane and the operator's shell
    must not share one cursor file, or whichever refreshes second consumes
    the events the other would see. The reader id defaults to the process id;
    an explicit ``--cursor <id>`` overrides it for a stable reader (a pane).
    """
    return str(os.getpid())


#: The identity of the last step a live ``--watch`` refresh printed, so a
#: refresh whose last step is the same (only the poll count/time advanced) can
#: update that line in place instead of appending a new one.
_follow_last_identity: contextvars.ContextVar[tuple[object, ...] | None] = contextvars.ContextVar(
    "_follow_last_identity", default=None
)


@dataclasses.dataclass
class _FollowWatchState:
    """The live ``--watch`` view.

    It records whether the summary was shown, how many rendered lines are
    currently on screen, and the delivery context each refresh has seen so far.

    ``--watch`` must not grow the terminal (issue #302 follow-up): it shows the
    summary once, then updates the last step's line in place as it advances,
    and only a genuinely new distinct step appends a new line. Keeping the
    summary flag and the on-screen line count in one object lets the render
    rewrite exactly the block it drew, so a refresh never leaves orphaned lines
    or repeats the summary.

    ``lanes`` remembers the lane, node and pull request of each (task, attempt)
    a refresh has already seen. A live watch only fetches the events after the
    cursor, so a ``loop.picked``/``session.started`` that arrived in an earlier
    refresh is not in the same batch as the ``task.progress`` it runs behind;
    carrying the context forward keeps the lane (and node and PR) named on
    every line of an active delivery, across refresh boundaries (t-GH-607).
    """

    summary_shown: bool = False
    lines_shown: int = 0
    lanes: dict[tuple[str, str | None], dict[str, str]] = dataclasses.field(default_factory=dict)
    #: A delivery's own follow pane sets this once its watched task's ``cleanup.done``
    #: is in the stream, so the watch stops refreshing a finished delivery (t-GH-769).
    ended: bool = False


def _follow_cursor_path(reader: str) -> pathlib.Path:
    """The cursor file for one reader: ``follow-cursor.<reader>``."""
    return CONFIG_DIR / f"follow-cursor.{reader}"


def _follow_once(
    cursor_path: pathlib.Path,
    *,
    watch: bool = False,
    state: _FollowWatchState | None = None,
    stop_task: str | None = None,
) -> tuple[bool, tuple[object, ...] | None]:
    """One follow refresh for one reader's cursor.

    Returns ``(had_events, identity)``: whether new events were shown, and the
    identity of the last rendered step (or None). The live ``--watch`` loop
    uses ``identity`` to update the last line in place when only the poll
    count/time of the same step changed, instead of appending a new line every
    refresh (issue #302 follow-up). ``stop_task`` is a delivery's own follow
    pane (``--cursor devorg-<task>``): once that task's ``cleanup.done`` is in
    the stream the pane has nothing left to show, so ``state.ended`` is set and
    the view stops instead of refreshing a finished delivery (t-GH-769).
    """
    cursor = _read_follow_cursor_path(cursor_path)
    batch = _durable_follow_batch(cursor)
    trace = CONFIG_DIR / "follow.jsonl"
    if batch is None:
        # No durable log: fall back to the temporary trace and say so.
        return _follow_recovery(trace, behind=False)
    events, latest, started_fresh = batch
    if not events:
        return _follow_no_events(trace, started_fresh=started_fresh)
    if _durable_behind_recovery(events[-1], trace):
        # The store is reachable but far behind the trace (a fresh or partial
        # store): show the recovery copy in the interim, never a stale timeline.
        return _follow_recovery(trace, behind=True)
    if state is not None and _delivery_finished(events, stop_task):
        state.ended = True
    identity = _print_follow_batch(events, started_fresh=started_fresh, watch=watch, state=state)
    _write_follow_cursor_path(cursor_path, latest)
    return True, identity


def _follow_no_events(trace: pathlib.Path, *, started_fresh: bool) -> tuple[bool, None]:
    """Answer a refresh for which the durable log had no events.

    A durable store that holds nothing while the recovery trace has events is
    the torn/missing case (t-GH-619): show the recovery copy with a degradation
    banner instead of a silently empty timeline.
    """
    if _recovery_trace_has_events(trace):
        return _follow_recovery(trace, behind=True)
    if started_fresh:
        print("dev-org follow: the event log is empty.")  # noqa: T201
    return False, None


def _delivery_finished(events: list[Event], stop_task: str | None) -> bool:
    """Whether the batch holds the ``cleanup.done`` of the task a pane watches."""
    if not stop_task:
        return False
    return any(event.event_type == "cleanup.done" and event.task_id == stop_task for event in events)


def _recovery_trace_has_events(trace: pathlib.Path) -> bool:
    """Whether the recovery trace holds any well-formed event; it reads at most one record."""
    return has_records(trace)


def _trace_latest_occurred(trace: pathlib.Path) -> datetime | None:
    """The newest ``occurred_at`` of the recovery trace, or None when empty."""
    newest: datetime | None = None
    for record in iter_trace(trace):
        occurred = record.get("occurred_at")
        if not occurred:
            continue
        try:
            at = _parse_ts(occurred)
        except ValueError:
            continue
        if newest is None or at > newest:
            newest = at
    return newest


def _durable_behind_recovery(durable_latest: Event, trace: pathlib.Path) -> bool:
    """Whether the durable store's newest event is far behind the recovery trace.

    The durable store is the authoritative event sink and the JSONL trace the
    recovery copy (t-GH-619). When the trace's newest event is meaningfully
    newer than the durable's, the store is fresh-or-partial; the view should
    show the recovery copy in the interim rather than a silently stale
    timeline. An event with no timestamp counts as behind whenever the trace
    holds anything.
    """
    newest = _trace_latest_occurred(trace)
    if newest is None:
        return False
    durable_at = durable_latest.occurred_at
    if durable_at is None:
        return True
    return newest - durable_at > timedelta(seconds=_FOLLOW_DURABLE_STALE_S)


def _follow_recovery(
    trace: pathlib.Path, *, behind: bool, store: TraceRecords | None = None
) -> tuple[bool, None]:
    """Show the recovery trace when the durable store cannot be trusted.

    ``behind`` is True when the durable store is reachable but empty or far
    behind the trace (the #614 degradation banner), False when the store is
    unreachable. Either way the view says why it is showing the recovery copy
    rather than a silently stale timeline. Returns ``(False, None)`` so a live
    ``--watch`` never treats recovered trace rows as durable-bound events.
    ``store`` is the narrow store the trace is loaded into; it defaults to the
    folder's own issue/attempt/event store, and a test may hand in a double.
    """
    if store is None:
        store = RecoveryStore()
    loaded = load_trace(trace, store)
    if not loaded:
        message = (
            "dev-org follow: the event log is empty."
            if behind
            else "dev-org follow: no events yet (durable log unreachable, trace empty)."
        )
        print(message)  # noqa: T201
        return False, None
    if behind:
        print(  # noqa: T201
            "dev-org follow: the durable event log is empty or behind the trace; "
            "showing the recovery trace in the interim."
        )
    else:
        # Unreachable: announce it loudly. The banner names the failed
        # component, the cause and the check command (t-GH-614).
        for line in text_fit.degraded_log_banner(
            note="showing the temporary trace: partial history, not the live event stream"
        ):
            print(line)  # noqa: T201
    rows = WorkView(store=store).snapshot()
    if not rows:
        print(f"dev-org follow: read {loaded} trace events but no work rows; nothing to show")  # noqa: T201
        return False, None
    for row in rows:
        # A trace session is never presented as a running one: it is labelled
        # partial, whatever its own recorded status (t-GH-614).
        progress = (
            str(row["last_verified_progress"]) if row["last_verified_progress"] else "no progress recorded"
        )
        print(f"  partial  {row['task_id']}: {progress}")  # noqa: T201
    return False, None


def _print_follow_batch(
    events: list[Event],
    *,
    started_fresh: bool,
    watch: bool = False,
    state: _FollowWatchState | None = None,
) -> tuple[object, ...] | None:
    """Print one batch's distinct steps; return the last step's identity.

    In live (watch) mode the terminal must not grow (issue #302 follow-up):
    the summary line is printed once, and a continuation of the same step
    (only its poll count/time advanced) rewrites that line in place instead
    of appending a new one. Only a genuinely new distinct step appends a
    line. ``state`` carries the summary flag and the last drawn line width so
    a refresh rewrites exactly what it drew. In a one-shot (non-watch) run the
    summary is printed every batch, which is the historical behaviour the
    documented-command tests pin.
    """
    what = "in the organisation log" if started_fresh else "new since the last refresh"
    read = _read_note()
    prior: dict[tuple[str, str | None], dict[str, str]] | None = state.lanes if state is not None else None
    steps = _collapse_steps(events)
    identity = steps[-1].identity if steps else None
    lines = _fitted_lines(_render_follow_lines(events, prior=prior), wrap=not watch)
    summary = f"dev-org follow: {len(events)} event(s) {what} ({len(steps)} distinct step(s)){read}"
    if not watch:
        _print_lines([summary, *lines])
        return identity
    if state is None:
        state = _FollowWatchState()
    _merge_follow_context(state, events)
    _print_live(state, summary, lines, identity)
    return identity


def _print_lines(lines: list[str]) -> None:
    """Print each line on its own row."""
    for line in lines:
        print(line)  # noqa: T201


def _print_live(
    state: _FollowWatchState, summary: str, lines: list[str], identity: tuple[object, ...] | None
) -> None:
    """Show the summary once, then keep the last line in place as it advances.

    The foreground loop clears the spinner line before each refresh, so the
    summary is the first thing an empty terminal shows.
    """
    if not state.summary_shown:
        _print_lines([summary])
        state.summary_shown = True
    if identity is not None and identity == _follow_last_identity.get() and lines:
        _rewrite_last_line(state, lines[-1])
        return
    _print_lines(lines)
    state.lines_shown = len(lines[-1]) if lines else 0
    _follow_last_identity.set(identity)


def _rewrite_last_line(state: _FollowWatchState, new_line: str) -> None:
    """Rewrite the line of the step already on screen, in place.

    It is padded with spaces so a shorter new line cannot leave stale trailing
    characters from the longer previous one.
    """
    pad = max(0, state.lines_shown - len(new_line))
    sys.stdout.write("\r" + new_line + " " * pad + "\r")
    sys.stdout.flush()
    state.lines_shown = len(new_line)


def _merge_follow_context(state: _FollowWatchState, events: list[Event]) -> None:
    """Advance the live watch's remembered delivery context by one batch.

    A live watch fetches only the events after its cursor, so the ``loop.picked``
    and ``session.started`` of a delivery can arrive in an earlier refresh than
    the ``task.progress`` it runs behind. The state keeps the newest lane, node
    and pull request of each (task, attempt) so the later batch still names them
    on every line (t-GH-607). A close frees the lane so a restarted run is not
    mislabelled; a pick or PR in this batch overrides what was remembered.
    """
    for event in events:
        if not event.task_id or not isinstance(event.payload, dict):
            continue
        key = (event.task_id, event.attempt_id)
        if event.event_type in ENDS:
            # An end forgets the whole delivery: a later refresh has nothing left to name.
            state.lanes.pop(key, None)
            continue
        state.lanes.setdefault(key, {}).update(told_by(event))


class LookbackEvents(Protocol):
    """The event reads a backward look calls, and nothing else from the store."""

    def all_events(self) -> list[Event]:
        """Every event in the log, oldest first."""
        ...

    def events_for_task(self, task_id: str) -> list[Event]:
        """Every event recorded for a task, in order."""
        ...


class LookbackLogUnreadableError(Exception):
    """A backward look found no durable log to read; the caller turns it into the error (CLI-R18)."""


def follow_lookback(
    store: LookbackEvents | None, *, task: str | None, since: str | None, until: str | None
) -> int:
    """Show one delivery's (or a time window's) distinct steps, in order (#199).

    Looks back into the durable log read-only: a ``--task`` reads that
    delivery's whole history; a time range filters the whole log. Either way
    the events are collapsed to their distinct steps (repeated identical poll
    rows fold into one) and printed in order — the truthful backward look the
    live stream does not provide. Nothing here changes the board, the store, or
    the work. Without a store it prints nothing and raises
    :class:`LookbackLogUnreadableError`, so a missing log never reads as an
    empty history (CLI-R8, BOX-R6).
    """
    if store is None:
        raise LookbackLogUnreadableError
    for line in _lookback_lines(_lookback_events(store, task, since, until), task, since, until):
        print(line)  # noqa: T201
    return 0


def _lookback_events(
    store: LookbackEvents, task: str | None, since: str | None, until: str | None
) -> list[Event]:
    """One delivery's whole history, or the whole log, narrowed to the time window."""
    events = store.events_for_task(task) if task else store.all_events()
    if not (since or until):
        return list(events)
    t0 = _parse_ts(since) if since else None
    t1 = _parse_ts(until) if until else None
    return [e for e in events if _in_time_range(e, t0, t1)]


def _lookback_lines(events: list[Event], task: str | None, since: str | None, until: str | None) -> list[str]:
    """The backward look's heading and its lines, or the line saying nothing was found."""
    steps = _collapse_steps(events)
    if not steps:
        scope = f"for {task}" if task else "in that range"
        return [f"dev-org follow: no events {scope}."]
    return [
        _lookback_heading(len(steps), task, since, until),
        *_fitted_lines(_render_follow_lines(events)),
    ]


def _lookback_heading(count: int, task: str | None, since: str | None, until: str | None) -> str:
    """How many distinct steps the backward look shows, and for what."""
    if task:
        return f"dev-org follow: {count} distinct step(s) for {task}{_read_note()}"
    window = (f" from {since}" if since else "") + (f" to {until}" if until else "")
    return f"dev-org follow: {count} distinct step(s){window}{_read_note()}"


def _in_time_range(event: Event, since: datetime | None, until: datetime | None) -> bool:
    """Whether an event falls in the requested backward-look window."""
    at = event.occurred_at or event.recorded_at
    if at is None:
        return False
    if since and at < since:
        return False
    return not (until and at > until)


def _open_event_log() -> tuple[psycopg.Connection, EventStore] | None:
    """The hub's durable log, opened read-only, offering only its events.

    None when there are no believable hub credentials (direct reach is hub-only,
    issue #211) or the database cannot be reached. The caller closes the connection.
    """
    if not hub_credentialed() or EVENT_LOG is None:
        return None
    try:
        conn = psycopg.connect(require_hub_dsn())
        return conn, EVENT_LOG(conn)
    except Exception:  # noqa: BLE001 - no durable log reachable
        return None


def durable_events() -> list[Event] | None:
    """Every event in the durable log, in order; None when unreachable.

    The durable log (issue #90) is the authoritative history. When the
    database cannot be reached, None is returned so the caller falls back
    honestly instead of pretending to a full history.

    Direct durable-store reach is hub-only (issue #211): without believable hub
    credentials nothing is read here at all — a node or session context is
    refused before any connection.
    """
    opened = _open_event_log()
    if opened is None:
        return None
    conn, store = opened
    try:
        events = store.all_events()
    except Exception:  # noqa: BLE001 - a read failure is a fallback, not an error
        conn.close()
        return None
    else:
        conn.close()
        return events


def durable_task_events(task_id: str) -> list[Event] | None:
    """The durable log's events of one task, in order; None when unreachable.

    A lane's tmux view asks for its delivery's session every five seconds. Reading
    every event of the log for that held each refresh at about 7 GB (issue #6751);
    the task's own rows are all it needs, and the log's task column selects them.
    """
    opened = _open_event_log()
    if opened is None:
        return None
    conn, store = opened
    try:
        return store.events_for_task(task_id)
    except psycopg.Error, OSError:
        return None
    finally:
        conn.close()


#: The largest number of events one ``follow`` refresh fetches (issue #169).
#: Bounding the batch keeps an observer refresh constant as history grows,
#: instead of re-reading the whole log on every render.
_FOLLOW_LIMIT = 200

#: How far the durable store may lag the recovery trace before a ``follow`` view
#: calls it "behind" and shows the recovery copy in the interim (t-GH-619). The
#: threshold is minutes, not seconds, so a few moments of normal buffering never
#: turns the view over to the trace.
_FOLLOW_DURABLE_STALE_S = 300

#: Where ``follow`` remembers the last sequence number it streamed, so the
#: next refresh continues from the cursor rather than from the start.
_FOLLOW_CURSOR = CONFIG_DIR / "follow-cursor"


def _read_follow_cursor_path(cursor_path: pathlib.Path) -> int | None:
    """The last streamed sequence number for one reader; None on first run.

    A missing or unreadable cursor file means the reader has not streamed
    yet (or the log was reset), so ``follow`` seeds itself with the recent
    tail instead of reprinting the whole history.
    """
    try:
        text = cursor_path.read_text(encoding="utf-8").strip()
        return int(text)
    except OSError, ValueError:
        return None


def _write_follow_cursor_path(cursor_path: pathlib.Path, seq: int) -> None:
    """Remember the streamed high-water sequence for one reader.

    Best-effort: a cursor write failure never fails the read. The next
    refresh passes this as the sequence to continue after.
    """
    try:
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        cursor_path.write_text(str(seq), encoding="utf-8")
    except OSError:
        return


def _read_follow_cursor() -> int | None:
    """Backward-compatible cursor read from the legacy single file."""
    return _read_follow_cursor_path(_FOLLOW_CURSOR)


def _write_follow_cursor(seq: int) -> None:
    """Backward-compatible cursor write to the legacy single file."""
    _write_follow_cursor_path(_FOLLOW_CURSOR, seq)


def _durable_follow_batch(cursor: int | None) -> tuple[list[Event], int, bool] | None:
    """The bounded next batch of events and the new high-water sequence.

    Returns None when the durable log is unreachable, so ``follow`` falls back
    to the temporary trace. ``started_fresh`` is true when the operator's
    cursor was absent or the log was reset, meaning the returned batch is the
    recent tail (a seed) rather than only the newly-appended events. The query
    is bounded by ``_FOLLOW_LIMIT`` and the connection is read-only, so this
    never recreates the schema and fetches at most ``_FOLLOW_LIMIT`` rows per
    refresh regardless of how long the history has grown.
    """
    opened = _open_event_log()
    if opened is None:
        return None
    conn, store = opened
    try:
        latest = store.latest_seq()
        if cursor is None:
            cursor = 0
        started_fresh = cursor <= 0 or cursor > latest
        # Seed with the recent tail on a fresh/reset log; continue from the
        # operator's cursor otherwise.
        after_seq = max(latest - _FOLLOW_LIMIT, 0) if started_fresh else cursor
        events = store.events_after(after_seq, limit=_FOLLOW_LIMIT)
    except Exception:  # noqa: BLE001 - a read failure is a fallback, not an error
        conn.close()
        return None
    else:
        conn.close()
        return events, latest, started_fresh
