"""What the ``status`` overview reads: the board, the durable log and the loop.

Everything here gathers facts and sorts them into the overview's view model;
:mod:`dev_org.entries.commands.status.render` turns that model into lines and a
document without reading anything itself.

The seams (``_now``, ``_board``, ``_store``, ``_attempt_of``, ``_last_sign``,
``_lane_facts``, ``_classify``) are called through the package
:mod:`dev_org.entries.commands.status`, so a test that replaces one there is honoured
here, as it was while this code lived in the package itself.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import cached_property
from typing import TYPE_CHECKING, Any, Protocol, cast

from dev_org.core.board.issues import status_door
from dev_org.entries.cli import cli_view, durable_store
from dev_org.entries.commands.status import in_flight
from dev_org.entries.commands.status.merged_today import merged_today
from dev_org.foundation.support import hub_repo
from dev_org.service import settings
from dev_org.service.delivery.attempts import settle
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_control import pause as loop_pause

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from dev_org.core.board.issues.status_door import BoardIssue
    from dev_org.foundation.state.models import Attempt, Event, Task

_PACKAGE = "dev_org.entries.commands.status"


class StatusRecords(settle.SettlingRecords, Protocol):
    """The stored records the overview reads: issues (kept as tasks), attempts and events.

    It also writes the ending of an attempt found dead, through the contract
    that settling declares. The view asks for these operations only, so a
    change to any other stored record does not reach it.
    """

    def all_tasks(self) -> list[Task]:
        """Return every task in the store, in no guaranteed order."""
        ...

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        ...

    def events_for_task(self, task_id: str) -> list[Event]:
        """Return every event recorded for a task, in order."""
        ...

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Return every event recorded for one attempt's run, in order."""
        ...


type LaneFacts = tuple[bool, str | None, str | None, str | None, str | None, str | None]


def _seam(name: str) -> Callable[..., Any]:
    """One seam as the package holds it now, so a test's replacement is used."""
    package = sys.modules.get(_PACKAGE)
    found = getattr(package, name) if package is not None else globals()[name]
    return cast("Callable[..., Any]", found)


def _trace() -> Path:
    """The trace the overview's flow row is read from."""
    return settings.CONFIG_DIR / "follow.jsonl"


# One issue, its newest attempt, and the state word its line two starts with.
type Entry = "tuple[BoardIssue, Attempt | None, str]"

#: The deliveries that may run at once (the overview's ``1 of 2``).
AT_ONCE = 2

#: The time an attempt gets before it is out of time (the ``of 30m``).
ATTEMPT_BUDGET = timedelta(minutes=30)

#: A block shows at most this many issues, then ``  and N more``; NEEDS YOU
#: is never shortened (CLI-R11).
MAX_SHOWN = 5


# --------------------------------------------------------------------------
# The seams: the board, the log, the loop, the clock. A test replaces each.
# --------------------------------------------------------------------------


def _now() -> datetime:
    """The moment the view is read, in local time."""
    return datetime.now().astimezone()


def _board(repo: str) -> list[BoardIssue]:
    """Every open issue, as the selector sees it."""
    return status_door.open_issues(board_wiring.fetch_open_issues, repo)


def _board_read_at() -> datetime | None:
    """When the board's last good read was kept, or None when no copy is kept."""
    return board_wiring.board_read_at()


def _look_every() -> float:
    """The seconds between the loop's looks (DEL-R11); the default when the settings do not parse."""
    try:
        return settings.load_limits().look_every_s
    except ValueError:  # the settings' own LimitsError: status still draws with the default
        return cli_view.STALE_AFTER.total_seconds() / 2


def _store() -> StatusRecords | None:
    """The durable log, read-only, or None when it cannot be reached."""
    try:
        return durable_store.open_store(read_only=True)
    except Exception:  # noqa: BLE001 - any failure here is one answer: the log is down
        return None


def _loop_state(*, board_ok: bool) -> cli_view.Loop:
    """What the loop is doing, from what this process can see of it.

    A loop that died holding its lock, with no stop asked for, is lost: that
    alarm goes before every other (CLI-R9). A board that cannot be reached
    pauses the loop. A stop asked for means the operator stopped it, also
    when the loop had paused itself before that. A pause the loop wrote and
    nothing has ended still stands. Otherwise the loop runs.
    """
    dead = status_door.dead_picker(_trace())
    asked = _stop_asked()
    if dead is not None and not asked:
        return cli_view.Loop(state="lost", at=dead.last_event_at)
    if not board_ok:
        return cli_view.Loop(state="paused", at=_seam("_now")(), cause="the board cannot be reached")
    if asked:
        return stopped_loop()
    pause = status_door.standing_pause(_trace())
    if pause is not None:
        return cli_view.Loop(state="paused", at=pause.since, cause=pause.cause)
    hold = status_door.standing_fix_hold(_trace())  # new issues wait for the loop's fixes (issue #6675)
    return cli_view.Loop(state="running", at=hold.since, cause=hold.words()) if hold else cli_view.Loop()


def stopped_loop() -> cli_view.Loop:
    """A loop the operator stopped, with the reason of a pause for planned work (issue #6640)."""
    held = loop_pause.read_pause()
    if held is None:
        return cli_view.Loop(state="stopped", at=_seam("_now")())
    return cli_view.Loop(state="stopped", at=held.since or _seam("_now")(), cause=f"paused: {held.reason}")


def _stop_asked() -> bool:
    """Whether somebody asked the loop to stop.

    A loop takes the marker away as it obeys, while the stored run state
    keeps the operator's stop until the next ``dev-org start``.
    """
    return loop_control.STOP_MARKER.exists() or loop_control._loop_run_state()[0] == "stopped"


def _issue_number(task_id: str, external_id: str | None) -> str | None:
    """The issue number a stored task stands for, when it stands for one.

    A task carries the board's own id in ``external_id``, and the loop names
    its tasks ``t-GH-<number>``; either way the number is the issue the
    operator types.
    """
    if external_id and external_id.isdigit():
        return external_id
    if task_id.startswith("t-GH-"):
        number = task_id.removeprefix("t-GH-")
        if number.isdigit():
            return number
    return None


class AttemptsByIssue:
    """The log's attempts by issue number, with the stored tasks read once.

    The overview asks for the attempt of every open issue. Reading all the
    tasks again for each one cost 13 seconds with 500 issues (issue #5615).
    """

    def __init__(self, store: StatusRecords) -> None:
        """Look into ``store``; nothing is read before the first question."""
        self._store = store

    @cached_property
    def _task_ids(self) -> dict[str, list[str]]:
        """The ids of the tasks that stand for each issue number."""
        found: dict[str, list[str]] = {}
        for task in self._store.all_tasks():
            number = _issue_number(task.id, task.external_id)
            if number is not None:
                found.setdefault(number, []).append(task.id)
        return found

    def newest(self, number: str) -> Attempt | None:
        """The attempt of the issue that started last, or None when there is none."""
        task_ids = self._task_ids.get(number, [])
        return _newest_attempt(a for task_id in task_ids for a in self._store.attempts_for_task(task_id))


def _attempt_of(log: StatusRecords | AttemptsByIssue | None, number: str) -> Attempt | None:
    """The newest attempt of the issue's task, or None when there is none.

    A caller that asks about many issues hands in one ``AttemptsByIssue``.
    """
    if log is None:
        return None
    attempts = log if isinstance(log, AttemptsByIssue) else AttemptsByIssue(log)
    return attempts.newest(number)


def _last_sign(store: StatusRecords | None, attempt: Attempt | None) -> datetime | None:
    """The newest event of an attempt that is a sign of life.

    The quiet record and the operator's own words are not one, so writing
    ``delivery.quiet`` never makes the attempt look alive again (DEL-R18).
    Nor is an event of a kind this reader does not know (LOG-R33).
    """
    if store is None or attempt is None:
        return None
    newest: datetime | None = None
    for event in store.events_for_attempt(attempt.id):
        if not status_door.is_sign_of_life(event.event_type):
            continue
        if newest is None or event.occurred_at > newest:
            newest = event.occurred_at
    return newest


def _quiet_recorded(store: StatusRecords | None, attempt: Attempt) -> bool:
    """Whether the attempt's newest record that counts is ``delivery.quiet``.

    A sign of life after it ends the quiet; the operator's own words do not
    (DEL-R18). An unreadable log records no quiet.
    """
    events = _events_or_none(store, attempt) or []
    quiet = False
    for event in sorted(events, key=lambda seen: seen.occurred_at):
        if event.event_type == "delivery.quiet":
            quiet = True
        elif status_door.is_sign_of_life(event.event_type):
            quiet = False
    return quiet


#: The lifecycle markers the supervisor (the night watch) uses to decide whether
#: a delivery is live: an *opening* marker opens a session/lane, a *closing* one
#: puts it to rest (t-GH-607, ADR-DEV-025). Status applies the same rule, so a
#: stale session a restart left behind is never counted as a running lane.
_LIVE_OPEN = frozenset({"session.started", "loop.picked"})
_LIVE_CLOSE = frozenset({"session.ended", "loop.delivered", "loop.failed", "delivery.finished"})
_LIVE_MARKERS = _LIVE_OPEN | _LIVE_CLOSE


def _newest_lane(events: Iterable[object]) -> tuple[bool, str | None]:
    """The supervisor's liveness of an attempt and the lane it ran in.

    Live exactly when the newest lifecycle marker opens a session that no
    later close has put to rest — the same rule the night watch uses. The
    lane is the one the newest open marker carried.
    """
    newest: object | None = None
    newest_at: datetime | None = None
    for event in events:
        seen = getattr(event, "event_type", None)
        if seen not in _LIVE_MARKERS:
            continue
        occurred = getattr(event, "occurred_at", None)
        if newest_at is None or (occurred is not None and occurred >= newest_at):
            newest_at = occurred
            newest = event
    if newest is None:
        return False, None
    event_type = getattr(newest, "event_type", "")
    payload = getattr(newest, "payload", None)
    if not isinstance(payload, dict):
        payload = {}
    lane = str(payload["lane"]) if isinstance(payload.get("lane"), str) else None
    live = event_type in _LIVE_OPEN
    return live, lane


def _lane_facts(
    store: StatusRecords | None, attempt: Attempt | None
) -> tuple[bool, str | None, str | None, str | None, str | None, str | None]:
    """Whether an attempt is a live lane, and its lane, agent, node, model, PR.

    ``live`` is decided by the supervisor's liveness rule (t-GH-607): an
    attempt is live exactly when its newest lifecycle marker opens a session
    (``session.started``/``loop.picked``) that no later closing marker
    (``session.ended``/``loop.delivered``/``loop.failed``/``delivery.finished``)
    has put to rest. This is the same rule the night watch uses to decide the
    loop is busy, so a stale session a restart left behind is never counted as
    a running lane. The lane, agent, node and model come back from the same
    events where the log journals them (the agent is the ``session.started``
    event's own ``source``, the engine that ran the delivery), and the pull
    request from ``pr.opened``.

    When the log cannot say (no store, or an attempt with no recorded run
    identity), the attempt keeps the historical reading: a ``running`` attempt
    is treated as live, so an unreadable log never silently hides running work.
    """
    events = _events_or_none(store, attempt)
    if not events:
        return True, None, None, None, None, None
    live, lane = _newest_lane(events)
    found: dict[str, str | None] = {"agent": None, "node": None, "model": None, "pr": None}
    for event in events:
        _read_event(event, found)
    return live, lane, found["agent"], found["node"], found["model"], found["pr"]


def _events_or_none(store: StatusRecords | None, attempt: Attempt | None) -> list[Event] | None:
    """The attempt's logged events, or None when the log cannot say."""
    if store is None or attempt is None:
        return None
    try:
        return store.events_for_attempt(attempt.id)
    except Exception:  # noqa: BLE001 - an unreadable log falls back to "running"
        return None


def _read_event(event: Event, found: dict[str, str | None]) -> None:
    """Note what one event says about where its lane runs, newest last."""
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type == "pr.opened" and isinstance(payload.get("pr"), (int, str)):
        found["pr"] = str(payload["pr"])
    if event.event_type != "session.started":
        return
    if event.source:
        found["agent"] = str(event.source)
    for key in ("model", "node"):
        if isinstance(payload.get(key), str):
            found[key] = str(payload[key])


def _settle(store: StatusRecords | None, attempt: Attempt, *, now: datetime) -> tuple[Attempt, bool]:
    """A running attempt as it really stands, and whether its session answers.

    An attempt past its claim whose session does not answer is written as
    ended ("died, no ending recorded", GH-990). When the log cannot say (no
    store, or no events recorded), it answers while its claim holds. An event
    of a kind this reader does not know is left out (LOG-R33).
    """
    if store is None:
        return attempt, True
    try:
        events = [e for e in store.events_for_attempt(attempt.id) if status_door.is_known(e.event_type)]
    except Exception:  # noqa: BLE001 - an unreadable log keeps the historical reading
        return attempt, True
    answers = settle.attempt_answers(events, now) if events else settle.attempt_claim_live(attempt, now)
    return settle.settle_dead_attempt(store, attempt, now=now, answers=answers), answers


# --------------------------------------------------------------------------
# The classification: every open issue that is not an epic in one block
# --------------------------------------------------------------------------


def _needs_you_kind(issue: BoardIssue, attempt: Attempt | None) -> str | None:
    """What the issue asks of the operator, or None when it asks nothing."""
    if attempt is not None and attempt.status == "waiting":
        return "question"
    if attempt is not None and attempt.status == "interrupted":
        return "stopped"
    labels = issue.labels
    if "partial" in labels or "needs:split" in labels:
        return "split"
    if "needs:human" in labels or "needs:decision" in labels:
        return "question"
    return None


def _classify(
    issues: list[BoardIssue], store: StatusRecords | None, *, now: datetime
) -> dict[str, list[Entry]]:
    """Every open issue that is not an epic, in exactly one block (CLI-R11).

    Quiet counts in RUNNING, failed in NEXT, partial in NEEDS YOU; an issue
    not marked ready or lacking its files waits in NEXT.
    """
    names = ("running", "checking", "next", "today", "needs_you")
    blocks: dict[str, list[Entry]] = {name: [] for name in names}
    log = None if store is None else AttemptsByIssue(store)
    for issue in issues:
        if "type:epic" in issue.labels:
            continue
        attempt = _seam("_attempt_of")(log, issue.external_id)
        block, entry = _place(issue, attempt, store, now)
        blocks[block].append(entry)
    return blocks


def _place(
    issue: BoardIssue, attempt: Attempt | None, store: StatusRecords | None, now: datetime
) -> tuple[str, Entry]:
    """The block one issue stands in, and its entry there.

    What the operator is asked comes first; then the newest attempt's status
    picks its rule from ``_BY_STATUS``; an issue with no such attempt waits
    in NEXT, ready or behind its gates.
    """
    kind = _needs_you_kind(issue, attempt)
    if kind is not None:
        return "needs_you", (issue, attempt, kind)
    place = _BY_STATUS.get(attempt.status) if attempt is not None else None
    if attempt is not None and place is not None:
        return place(issue, attempt, store, now)
    return "next", (issue, attempt, _gate_state(issue))


def _place_running(
    issue: BoardIssue, attempt: Attempt, store: StatusRecords | None, now: datetime
) -> tuple[str, Entry]:
    """A running attempt: running or quiet until its PR opens (CLI-R20), or NEXT when dead or stale."""
    attempt, answers = _settle(store, attempt, now=now)
    if attempt.status != "running":
        # Past its claim with nothing alive: written as ended (GH-990).
        return "next", (issue, attempt, "died")
    stage = in_flight.stage(_events_or_none(store, attempt) or [])
    if stage == "opened":
        return "checking", (issue, attempt, "checking")
    if stage != "finishing" and not _lane_running(store, attempt, now=now, answers=answers):
        # A stale session a restart left behind: the newest lifecycle marker
        # closed it, so it is not a running lane (t-GH-607). It waits in NEXT
        # for a pick, never counted as running capacity.
        return "next", (issue, attempt, "stale")
    seen = _seam("_last_sign")(store, attempt)
    silent = seen is not None and (now - seen) >= cli_view.QUIET_AFTER
    quiet = silent or _quiet_recorded(store, attempt)
    return "running", (issue, attempt, "quiet" if quiet else "running")


def _lane_running(store: StatusRecords | None, attempt: Attempt, *, now: datetime, answers: bool) -> bool:
    """Whether the supervisor counts the attempt's lane as live and running (t-GH-607, GH-990)."""
    live = _seam("_lane_facts")(store, attempt)[0]
    return bool(live) and settle.attempt_running(attempt, now=now, answers=answers)


def _place_failed(
    issue: BoardIssue, attempt: Attempt, _store: StatusRecords | None, _now: datetime
) -> tuple[str, Entry]:
    """A failed attempt waits in NEXT to be tried again."""
    return "next", (issue, attempt, "failed")


def _place_ended(
    issue: BoardIssue, attempt: Attempt, _store: StatusRecords | None, now: datetime
) -> tuple[str, Entry]:
    """A completed attempt, placed by ``_place_completed``."""
    block, state = _place_completed(issue, attempt, now)
    return block, (issue, attempt, state)


#: The rule for each attempt status that decides the block on its own.
_BY_STATUS: dict[str, Callable[[BoardIssue, Attempt, StatusRecords | None, datetime], tuple[str, Entry]]] = {
    "running": _place_running,
    "failed": _place_failed,
    "completed": _place_ended,
}


def _gate_state(issue: BoardIssue) -> str:
    """``ready`` when the issue is clear to deliver, else ``waiting``."""
    return "ready" if status_door.eligible(issue) is None else "waiting"


def _place_completed(issue: BoardIssue, attempt: Attempt, now: datetime) -> tuple[str, str]:
    """Where a completed attempt stands: checking, done today, or the gates."""
    if issue.has_open_pr:
        return "checking", "checking"
    if _ended_today(attempt, now):
        return "today", "done"
    return "next", _gate_state(issue)


def _ended_today(attempt: Attempt | None, now: datetime) -> bool:
    """Whether an attempt ended since local midnight (the TODAY block)."""
    if attempt is None or attempt.ended_at is None:
        return False
    return _is_today(attempt.ended_at, now)


def _is_today(moment: datetime, now: datetime) -> bool:
    """Whether a moment lies since local midnight."""
    midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return cli_view.local(moment) >= midnight


def _today_endings(
    store: StatusRecords | None,
    open_numbers: frozenset[str],
    *,
    now: datetime,
    merged: set[str] | None = None,
) -> dict[str, set[str]]:
    """The issues merged, failed or ended partial today, read from the log (t-GH-991).

    The board lists only open issues, and an issue closes when its pull
    request merges, so today's merges are read here from every task the log
    holds: a ``pr.merged`` trace record today (``merged``), a ``pr.merged``
    event of a newest attempt that ended today, or a completed one that
    ended today on an issue the board no longer lists as open. A newest
    attempt that failed today counts as failed, and one whose events name a
    partial outcome today counts as partial. Each issue lands in one count
    at most, a merge first. An unreadable log answers with no endings.
    """
    endings: dict[str, set[str]] = {"merged": set(merged or ()), "failed": set(), "partial": set()}
    if store is None:
        return endings
    try:
        for task in store.all_tasks():
            number = _issue_number(task.id, task.external_id)
            if number is None:
                continue
            kind = _ending_of(store, task.id, number in open_numbers, now=now)
            if kind is not None:
                endings[kind].add(number)
    except Exception:  # noqa: BLE001 - an unreadable log adds nothing to the counts
        return {"merged": set(), "failed": set(), "partial": set()}
    endings["failed"] -= endings["merged"]
    endings["partial"] -= endings["merged"] | endings["failed"]
    return endings


def _ending_of(store: StatusRecords, task_id: str, is_open: bool, *, now: datetime) -> str | None:  # noqa: FBT001
    """How one task ended today: ``merged``, ``failed``, ``partial``, or None.

    Only the newest attempt's own events are read, and only when it ended
    today: reading every task's events read the whole log, minutes in all
    (issue #6750). A merge today on an older attempt comes from the trace.
    """
    newest = _newest_attempt(store.attempts_for_task(task_id))
    if newest is None or not _ended_today(newest, now):
        return None
    events = store.events_for_attempt(newest.id)
    if _merged_today(events, now):
        return "merged"
    if newest.status == "failed":
        return "failed"
    if _ended_partial(events, newest.id):
        return "partial"
    if newest.status == "completed" and not is_open:
        return "merged"
    return None


def _merged_today(events: Iterable[Event], now: datetime) -> bool:
    """Whether one of a task's events is a pull request merged today."""
    return any(e.event_type == "pr.merged" and _is_today(e.occurred_at, now) for e in events)


def _newest_attempt(attempts: Iterable[Attempt]) -> Attempt | None:
    """The attempt that started last, or None when there is none."""
    newest: Attempt | None = None
    for attempt in attempts:
        if newest is None or attempt.started_at > newest.started_at:
            newest = attempt
    return newest


def _ended_partial(events: Iterable[Event], attempt_id: str) -> bool:
    """Whether an event of this attempt names a partial outcome."""
    return any(_is_partial(e) for e in events if e.attempt_id == attempt_id)


def _is_partial(event: Event) -> bool:
    """Whether one event's payload names a partial outcome."""
    payload = event.payload
    return isinstance(payload, dict) and payload.get("outcome") == "partial"


@dataclass(frozen=True)
class _View:
    """What every line of the view needs to know about the moment and the page."""

    now: datetime
    width: int
    ascii_marks: bool
    picked: str | None = None
    store: StatusRecords | None = None

    def lane_facts(self, attempt: Attempt | None) -> LaneFacts:
        """The lane facts of one attempt, read from this view's log for the drawing."""
        facts: LaneFacts = _seam("_lane_facts")(self.store, attempt)
        return facts


def _order_blocks(blocks: dict[str, list[Entry]]) -> tuple[list[Entry], list[Entry]]:
    """The order CLI-R11 fixes: longest-standing first, pick order, newest last.

    Returns the ready and the waiting entries of NEXT, after the blocks have
    been put in their order; the caller reads the other blocks as they stand.
    """

    def started_first(entry: Entry) -> float:
        started = entry[1].started_at if entry[1] is not None else None
        return cli_view.local(started).timestamp() if started else 0.0

    def wait_key(entry: Entry) -> tuple[int, float, int]:
        ended = entry[1].ended_at if entry[1] is not None else None
        if ended is None:
            return (1, 0.0, int(entry[0].external_id))
        return (0, cli_view.local(ended).timestamp(), int(entry[0].external_id))

    blocks["running"].sort(key=started_first)
    blocks["checking"].sort(key=started_first)
    ready = [entry for entry in blocks["next"] if entry[2] == "ready"]
    waiting = [entry for entry in blocks["next"] if entry[2] != "ready"]
    ready.sort(key=lambda entry: (status_door.priority_of(entry[0]), int(entry[0].external_id)))
    blocks["needs_you"].sort(key=wait_key)
    blocks["today"].sort(key=lambda entry: int(entry[0].external_id))
    blocks["next"] = ready + waiting
    return ready, waiting


def _sources(*, board_ok: bool, log_ok: bool, board_error: str, now: datetime) -> list[cli_view.Source]:
    """The two sources the overview reads, with what each could not say."""
    return [
        cli_view.Source(
            name="board",
            state=cli_view.SourceState.OK if board_ok else cli_view.SourceState.UNREACHABLE,
            read_at=now if board_ok else None,
            since=None if board_ok else now,
            reason=None if board_ok else board_error,
        ),
        cli_view.Source(
            name="log",
            state=cli_view.SourceState.OK if log_ok else cli_view.SourceState.UNREACHABLE,
            read_at=now if log_ok else None,
            since=None if log_ok else now,
            reason=None if log_ok else "the durable log cannot be read",
        ),
    ]


def _aged_sources(repo: str, sources: list[cli_view.Source]) -> list[cli_view.Source]:
    """The sources with the board's last good read and the two-look limit (CLI-R17).

    The board's last good read is when its copy was kept: older than now when
    the read fell back to that copy. A local board keeps no copy.
    """
    limit = cli_view.stale_after(_seam("_look_every")())
    kept_at = None if repo.startswith("local:") else _seam("_board_read_at")()
    aged = [replace(source, stale_after=limit) for source in sources]
    board = aged[0]
    if kept_at is not None and board.read_at is not None:
        aged[0] = replace(board, read_at=min(kept_at, board.read_at))
    return aged


@dataclass(frozen=True)
class Overview:
    """The overview's view model: what was read, sorted into its blocks.

    The text lines and the ``dev-org.view.v1`` document are both drawn from
    this one object (P14), so a script and a person read the same facts.
    """

    now: datetime
    repo: str
    loop: cli_view.Loop
    sources: list[cli_view.Source]
    blocks: dict[str, list[Entry]]
    ready: list[Entry]
    waiting: list[Entry]
    view: _View
    trace_records: list[dict[str, object]]
    #: The issues the log says merged, failed or ended partial today, open
    #: or closed (t-GH-991); the counts of TODAY add the open blocks to these.
    endings: dict[str, set[str]] = field(default_factory=dict)
    #: The ready issues whose text has a fault, each with its first fault (issue #5701).
    ready_faults: list[status_door.ReadyFault] = field(default_factory=list)

    @property
    def board_ok(self) -> bool:
        """Whether the board answered this read."""
        return self.sources[0].state is cli_view.SourceState.OK

    @property
    def log_ok(self) -> bool:
        """Whether the durable log answered this read."""
        return self.sources[1].state is cli_view.SourceState.OK

    @property
    def picked(self) -> str | None:
        """The issue the next pick takes, or None when nothing is ready."""
        return self.view.picked

    def loop_lines(self) -> list[str]:
        """One line per loop process this machine runs, read when drawn."""
        return status_door.loop_lines()

    def flow_lines(self) -> list[str]:
        """The FLOW row, read from the trace when drawn."""
        return status_door.flow_lines(_trace(), self.now)

    def flow_document(self) -> dict[str, object]:
        """The FLOW figures of the document, read from the trace when drawn."""
        return status_door.flow_document(_trace(), self.now)

    def remembered_stalls(self) -> list[dict[str, object]]:
        """The open stalls the stall watch's own memory holds, read when drawn (issue #5549)."""
        return status_door.remembered_stalls(self.now)

    def today_counts(self) -> tuple[int, int, int]:
        """How many deliveries merged, failed and ended partial today, each once.

        The open blocks and the log's endings are joined by issue number, so
        a merge whose issue closed today counts, and nothing counts twice.
        """
        now = self.now
        merged = {e[0].external_id for e in self.blocks["today"]} | self.endings.get("merged", set())
        failed = {
            e[0].external_id for e in self.blocks["next"] if e[2] == "failed" and _ended_today(e[1], now)
        } | self.endings.get("failed", set())
        partial = {
            e[0].external_id for e in self.blocks["needs_you"] if e[2] == "split" and _ended_today(e[1], now)
        } | self.endings.get("partial", set())
        failed -= merged
        partial -= merged | failed
        return len(merged), len(failed), len(partial)


def read_overview(
    trace_records: list[dict[str, object]],
    repo: str | None = None,
    *,
    board: Callable[[str], list[BoardIssue]] | None = None,
) -> Overview:
    """Read the board of ``repo`` (or ``board``'s answer) and the log once, and sort every open issue."""
    now = _seam("_now")()
    repo = repo or hub_repo.hub_repository()
    board_ok, board_error = True, ""
    try:
        issues = (board or _seam("_board"))(repo)
    except Exception as error:  # noqa: BLE001 - every board failure is one answer: paused
        issues, board_ok, board_error = [], False, str(error)
    store = _seam("_store")()
    log_ok = store is not None
    loop = _loop_state(board_ok=board_ok)
    sources = _aged_sources(
        repo, _sources(board_ok=board_ok, log_ok=log_ok, board_error=board_error, now=now)
    )
    blocks = _seam("_classify")(issues, store, now=now)
    open_numbers = frozenset(issue.external_id for issue in issues)
    merged = merged_today(trace_records, now)
    endings = _today_endings(store, open_numbers, now=now, merged=merged) if board_ok else {}
    ready, waiting = _order_blocks(blocks)
    picked = ready[0][0].external_id if ready else None
    view = _View(
        now=now, width=cli_view.view_width(), ascii_marks=cli_view.ascii_marks(), picked=picked, store=store
    )
    return Overview(
        now=now,
        repo=repo,
        loop=loop,
        sources=sources,
        blocks=blocks,
        ready=ready,
        waiting=waiting,
        view=view,
        trace_records=trace_records,
        endings=endings,
        ready_faults=status_door.ready_faults(issues),
    )


def needs_you_count() -> int:
    """How many items still need the operator (CLI-R25), as the overview counts them.

    The count the ``answer`` command ends with. When the board cannot be read
    the count cannot be known: the overview would open with an alarm, so this
    returns 0 and the caller reads that as "cannot count".
    """
    numbers = needs_you_numbers()
    return 0 if numbers is None else len(numbers)


def needs_you_numbers() -> frozenset[str] | None:
    """The issues that still need the operator (CLI-R25), or None when the board cannot be read.

    A stop counts from these, so it can add the issue it just stopped once,
    and say the count is unknown rather than 0 for a lost board (BOX-R6).
    """
    try:
        issues = _seam("_board")(hub_repo.hub_repository())
    except Exception:  # noqa: BLE001 - a lost board is "cannot count", never a crash
        return None
    blocks = _seam("_classify")(issues, _seam("_store")(), now=_seam("_now")())
    return frozenset(entry[0].external_id for entry in blocks["needs_you"])
