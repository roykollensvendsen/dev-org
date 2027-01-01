"""The state of one issue and of the loop, read from the log's events alone.

The printed log page (:mod:`dev_org.core.observe.views.views.log_view`) and the tmux
windows both name an issue's state and count what needs the operator. This
module decides those from the records: the state word and mark of an issue
(BOARD-R18), the count of open asks, and the alarm in front of it (CLI-R9).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import EVENT_TYPES, QUIET_S, LogRecord

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import tzinfo

#: The state marks of the vocabulary, UTF-8 first and ASCII second. A mark
#: stands only in line 1; no event line carries one (LOG-R14).
MARKS: dict[str, tuple[str, str]] = {
    "waiting": ("…", "."),
    "ready": ("○", "o"),
    "running": ("●", "*"),
    "quiet": ("‖", "="),
    "checking": ("◷", "~"),
    "needs you": ("?", "?"),
    "partial": ("◐", "%"),
    "failed": ("✗", "x"),
    "done": ("✓", "v"),
}

#: The events that are not a sign of life: the quiet itself and the
#: operator's own words (the vocabulary's "sign of life").
NOT_A_SIGN_OF_LIFE = frozenset(
    {
        "delivery.quiet",
        "operator.asked",
        "operator.answered",
        "operator.said",
    }
)

#: The record store's own events of a running delivery that the log
#: catalogue does not name. With the catalogue they are every kind a store
#: reader knows; any other kind came from a newer writer (LOG-R33).
STORE_ONLY_EVENTS = frozenset(
    {
        "loop.picked",
        "loop.delivered",
        "loop.failed",
        "session.started",
        "session.create",
        "session.prompt",
        "session.usage",
        "task.progress",
        "task.tool",
    }
)


def is_known(event_type: str) -> bool:
    """Whether a reader of the record store knows this kind of event (LOG-R33)."""
    return event_type in EVENT_TYPES or event_type in STORE_ONLY_EVENTS


def is_sign_of_life(event_type: str) -> bool:
    """Whether an event shows its delivery alive; an unknown kind never does (LOG-R33)."""
    return is_known(event_type) and event_type not in NOT_A_SIGN_OF_LIFE


def local_time(occurred_at: str, tz: tzinfo | None) -> datetime | None:
    """A record's time in the zone the page names; None when it cannot be read."""
    try:
        moment = datetime.fromisoformat(occurred_at)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(tz) if tz is not None else moment


def needs_you_count(records: Sequence[LogRecord]) -> int:
    """What needs the operator now: the open asks and a paused loop.

    Every open ``NEEDS YOU`` is one item, a partial issue among them
    through the split it asks for. The paused loop counts as one item; a
    loop the operator stopped does not count (the vocabulary).
    """
    return len(_open_asks(records)) + (1 if _pause_open(records) else 0)


def alarm(records: Sequence[LogRecord]) -> str | None:
    """The first alarm that holds in front of the count, or None.

    The list is closed (CLI-R9): ``LOOP LOST:``, ``LOOP PAUSED:``,
    ``LOG DOWN:`` or ``loop stopped:``. Three of these the log itself can
    decide; ``LOOP LOST:`` waits for the loop's lock.
    """
    if _pause_open(records):
        return "LOOP PAUSED:"
    if _down_open(records):
        return "LOG DOWN:"
    if _stop_current(records):
        return "loop stopped:"
    return None


def issue_mark(records: Sequence[LogRecord], *, read_at: datetime, utf8: bool = True) -> str:
    """The mark of one issue, from its own events alone.

    The state is the first row of the board page's table that holds
    (BOARD-R18), decided from the log where the table says "the log". The
    mark is the vocabulary's; the ASCII mark is used where the locale is
    not UTF-8 (CLI-R15).
    """
    return MARKS[issue_state(records, read_at=read_at)][0 if utf8 else 1]


def issue_state(records: Sequence[LogRecord], *, read_at: datetime) -> str:
    """The state word of one issue, from its own events (BOARD-R18).

    The first row of the board page's table that holds, in the table's
    order: done, running, quiet, partial, needs you, checking, waiting,
    failed, ready. The rows the table says "the log" decides, the log
    decides here; a row only GitHub knows is never reached, because a view
    is built from the events alone.
    """
    state = _state_of_the_course(records, read_at=read_at)
    if state is not None:
        return state
    return _state_of_the_end(records)


def _state_of_the_course(records: Sequence[LogRecord], *, read_at: datetime) -> str | None:
    """The state while the delivery stands as it is, or None when it has ended.

    The table's first rows: done, running, quiet, partial, needs you and
    checking. None when the newest attempt has ended and none of these
    holds, so the end decides the state.
    """
    if any(record.event_type in {"issue.closed", "pr.merged"} for record in records):
        # Merged, and closed or closing within the same second: done.
        return "done"
    under_way = _in_flight(records, read_at=read_at)
    if under_way in ("running", "quiet"):
        return under_way
    if _newest_outcome(records) == "partial":
        return "partial"
    if _open_asks(records):
        return "needs you"
    if under_way == "checking":
        return "checking"
    return None


def _state_of_the_end(records: Sequence[LogRecord]) -> str:
    """The state an ended delivery leaves: waiting, failed, running or ready."""
    outcome = _newest_outcome(records)
    if outcome == "stopped" or _refused_last(records):
        return "waiting"
    if outcome == "failed":
        return "failed"
    if any(record.event_type == "delivery.picked" for record in records):
        # Picked, and the attempt is about to start: in flight.
        return "running"
    return "ready"


def _refused_last(records: Sequence[LogRecord]) -> bool:
    """Whether the newest end is a refusal; a later attempt's own end counts instead."""
    ends = [
        record.event_type
        for record in records
        if record.event_type in {"delivery.refused", "delivery.finished"}
    ]
    return ends[-1:] == ["delivery.refused"]


def _open_asks(records: Sequence[LogRecord]) -> list[LogRecord]:
    """The ``NEEDS YOU`` lines that still wait: asked and never answered."""
    answered = {
        record.payload.get("asked_event") for record in records if record.event_type == "operator.answered"
    }
    return [
        record
        for record in records
        if record.event_type == "operator.asked" and record.event_id not in answered
    ]


def _pause_open(records: Sequence[LogRecord]) -> bool:
    """Whether a ``LOOP PAUSED`` is open: paused and never resumed or stopped."""
    paused = False
    for record in records:
        if record.event_type == "loop.paused":
            paused = True
        elif record.event_type in {"loop.resumed", "loop.stopped"}:
            paused = False
    return paused


def _down_open(records: Sequence[LogRecord]) -> bool:
    """Whether the log is down: the newest source word is ``LOG DOWN``."""
    down = False
    for record in records:
        if record.event_type == "source.lost":
            down = True
        elif record.event_type == "source.back":
            down = False
    return down


def _stop_current(records: Sequence[LogRecord]) -> bool:
    """Whether the loop is stopped: the newest word is ``loop stopped``."""
    stopped = False
    for record in records:
        if record.event_type == "loop.started":
            stopped = False
        elif record.event_type == "loop.stopped":
            stopped = True
    return stopped


def _newest_outcome(records: Sequence[LogRecord]) -> str | None:
    """The outcome of the newest ``delivery.finished``, if any."""
    outcome = None
    for record in records:
        if record.event_type == "delivery.finished":
            named = record.payload.get("outcome")
            outcome = named if isinstance(named, str) else None
    return outcome


def _in_flight(records: Sequence[LogRecord], *, read_at: datetime) -> str | None:
    """The state of an attempt under way, or None when none is in flight.

    An attempt is under way from ``delivery.started`` until its pull
    request waits for checks or the attempt ends. While it is under way
    it is checking once its pull request opened, and quiet when it has
    shown no sign of life for ten minutes or an open ``QUIET`` stands.
    """
    under_way, checking, quiet = _course(records)
    if not under_way:
        return None
    if checking:
        return "checking"
    if quiet:
        return "quiet"
    last_sign = _last_sign(records, read_at.tzinfo)
    if last_sign is not None and read_at - last_sign >= timedelta(seconds=QUIET_S):
        return "quiet"
    return "running"


def _course(records: Sequence[LogRecord]) -> tuple[bool, bool, bool]:
    """Where the issue's course stands now: under way, checking, or quiet."""
    under_way = checking = quiet = False
    for record in records:
        event = record.event_type
        if event == "delivery.refused":
            under_way = False
        elif event == "delivery.started":
            under_way, checking = True, False
        elif event == "pr.opened":
            checking = True
        elif event in {"delivery.finished", "pr.merged"}:
            under_way, checking, quiet = False, False, False
        elif event == "delivery.quiet":
            quiet = True
        elif event in EVENT_TYPES and event not in NOT_A_SIGN_OF_LIFE:
            # A sign of life ends the quiet: the attempt speaks again. An
            # event this reader does not know is never a sign of life (LOG-R33).
            quiet = False
    return under_way, checking, quiet


def _last_sign(records: Sequence[LogRecord], tz: tzinfo | None) -> datetime | None:
    """The newest sign of life of the issue's events, in the page's zone."""
    last_sign: datetime | None = None
    for record in records:
        if record.event_type not in EVENT_TYPES or record.event_type in NOT_A_SIGN_OF_LIFE:
            continue
        local = local_time(record.occurred_at, tz)
        if local is not None:
            last_sign = local
    return last_sign
