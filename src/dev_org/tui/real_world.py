"""The demo's world filled from dev-org's own trace instead of made-up numbers (issue #1239).

The screens moved in issue #1230 read a :class:`~dev_org.tui.world.World`.
This module builds one from the event trace the loop writes, counting each
figure the same way dev-org's own commands do: merged today through the
buckets ``dev-org flow --hourly`` draws, lanes from the deliveries that have
started and not ended, and the board from the latest ``loop.skipped`` event
of each issue. Fields dev-org has no data for (places, spend, moves) stay
empty, so their panels still draw.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, tzinfo
from typing import TYPE_CHECKING

from dev_org.core.flow import hourly as flow_hourly
from dev_org.follow.trace_tail import ENDS, STARTS, issue_number, record_issue
from dev_org.tui import board_order, real_events
from dev_org.tui.world import Hub, Issue, Machine, Session, World

if TYPE_CHECKING:
    from collections.abc import Collection


def merged_today(records: list[dict[str, object]], *, now: datetime, zone: tzinfo | None = None) -> int:
    """Pull requests merged since local midnight, counted by ``flow --hourly``'s own buckets."""
    local = now.astimezone(zone)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = flow_hourly.buckets(records, since=midnight, now=now, width=timedelta(hours=1), zone=zone)
    return sum(row.merged for row in rows)


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


#: A delivery has 30 minutes; one whose last event is older than this, with no
#: live process, has ended unseen and is not a busy lane (issue #1600).
QUIET_AFTER = timedelta(minutes=60)


def running(
    records: list[dict[str, object]],
    *,
    now: datetime | None = None,
    closed: Collection[int] = (),
    live: Collection[int] = (),
) -> dict[int, dict[str, object]]:
    """The deliveries that started and have not ended, by issue number: the busy lanes.

    Each payload also carries ``picked_at``, the start's own time, and the
    ``engine`` the loop's ``loop.engine_chosen`` named after the pick (issue #1387).
    An issue in ``closed`` is never running; with ``now`` given, neither is one
    whose last event is older than :data:`QUIET_AFTER` unless it is in ``live``.
    """
    open_, last = _open_deliveries(records)
    return {
        number: payload
        for number, payload in open_.items()
        if number not in closed and (number in live or not _silent(last.get(number), now))
    }


def _open_deliveries(
    records: list[dict[str, object]],
) -> tuple[dict[int, dict[str, object]], dict[int, object]]:
    """Each delivery started and not ended, by issue number, and when each was last heard from."""
    open_: dict[int, dict[str, object]] = {}
    last: dict[int, object] = {}
    for record in records:
        number = record_issue(record)
        if number is None:
            continue
        _follow(open_, number, record)
        if number in open_ and record.get("event_type") != "loop.skipped":
            last[number] = record.get("occurred_at")
    return open_, last


def _follow(open_: dict[int, dict[str, object]], number: int, record: dict[str, object]) -> None:
    """Change the open deliveries by one record: a start, the engine chosen, or an end."""
    kind = record.get("event_type")
    if kind in STARTS:
        open_[number] = {**_payload(record), "picked_at": record.get("occurred_at")}
    elif kind == "loop.engine_chosen" and number in open_:
        open_[number]["engine"] = _payload(record).get("engine")
    elif kind in ENDS:
        open_.pop(number, None)


def _silent(when: object, now: datetime | None) -> bool:
    """Whether a delivery last heard from at ``when`` has been quiet too long; never without ``now``."""
    return now is not None and minutes_since(when, now) > _QUIET_MINUTES


_QUIET_MINUTES = QUIET_AFTER.total_seconds() / 60


def minutes_since(when: object, now: datetime) -> float:
    """Whole minutes from a trace time to ``now``; 0 for a time that cannot be read."""
    try:
        start = datetime.fromisoformat(str(when or ""))
    except ValueError:
        return 0.0
    if start.tzinfo is None:
        start = start.replace(tzinfo=now.tzinfo)
    return max(0.0, (now - start).total_seconds() / 60)


def skipped(records: list[dict[str, object]]) -> dict[int, dict[str, object]]:
    """Each issue's latest ``loop.skipped`` payload, in the order the loop last named them."""
    latest: dict[int, dict[str, object]] = {}
    for record in records:
        if record.get("event_type") != "loop.skipped":
            continue
        number = issue_number(_payload(record).get("external_id"))
        if number is not None:
            latest.pop(number, None)
            latest[number] = _payload(record)
    return latest


def without_repeats(records: list[dict[str, object]]) -> list[dict[str, object]]:
    """The records without the skips that say again what the issue's last skip said (issue #4455).

    The loop writes a skip for every waiting issue on every look: 154 000 of the
    177 000 records of 25 December. The first skip with a reason stays, for the
    events, and each issue's newest, for the board and its order.
    """
    reasons: dict[object, object] = {}
    newest: dict[object, int] = {}
    kept: list[int] = []
    for index, record in enumerate(records):
        if record.get("event_type") == "loop.skipped":
            payload = _payload(record)
            issue, reason = payload.get("external_id"), payload.get("reason")
            newest[issue] = index
            if issue is not None and issue in reasons and reasons[issue] == reason:
                continue
            reasons[issue] = reason
        kept.append(index)
    return [records[index] for index in sorted({*kept, *newest.values()})]


def _priority(payload: dict[str, object]) -> int:
    raw = str(payload.get("priority") or "").lstrip("Pp")
    return int(raw) if raw.isdigit() else 2


def _waiting_issue(project: str, number: int, payload: dict[str, object]) -> Issue:
    """The board's row for an issue the loop passed over, with the reason it gave."""
    reason = str(payload.get("reason") or "")
    state = "ready" if board_order.readiness(reason) == "ready" else "waiting"
    title = str(payload.get("title") or "")
    return Issue(project, number, title, state, prio=_priority(payload), why=reason)


def _running_issue(project: str, number: int, payload: dict[str, object]) -> Issue:
    """The board's row for an issue a delivery is working on."""
    return Issue(project, number, str(payload.get("title") or ""), "running", prio=_priority(payload))


def _session(project: str, number: int, payload: dict[str, object], now: datetime) -> Session:
    """The session working on an issue: its lane, its engine and how long it has run."""
    lane = str(payload.get("lane") or "a")
    engine = str(payload.get("engine") or "")
    minutes = minutes_since(payload.get("picked_at"), now)
    return Session(project, number, "hub", "this machine", lane, engine, minutes=minutes)


def clock_at(now: datetime, zone: tzinfo | None = None) -> int:
    """The minute of the day the view's clock shows at ``now``, in ``zone`` or the machine's own."""
    local = now.astimezone(zone)
    return local.hour * 60 + local.minute


def build(
    records: list[dict[str, object]],
    *,
    now: datetime,
    project: str = "dev-org",
    lanes: int = 0,
    zone: tzinfo | None = None,
) -> World:
    """A world whose every figure comes from the trace; nothing is made up or random.

    Every time is shown in ``zone``; None means the machine's own local zone,
    whatever zone ``now`` was given in (issue #1338).
    """
    zone = zone or now.astimezone().tzinfo
    world = World.__new__(World)
    world.real = True
    world.rng = random.SystemRandom()  # only the owner's actions draw on it; the figures never do
    world.clock = clock_at(now, zone)
    world.places = {}
    busy = running(records, now=now)
    world.machines = [Machine("hub", "this machine", lanes, busy=len(busy))]
    hub = Hub(
        project, "hub", "this machine", "", lanes, 0.0, 0.0, "", merged_today(records, now=now, zone=zone)
    )
    world.hubs = [hub]
    waiting = [
        _waiting_issue(project, number, payload)
        for number, payload in skipped(records).items()
        if number not in busy
    ]
    world.issues = waiting + [_running_issue(project, number, payload) for number, payload in busy.items()]
    world.sessions = [_session(project, number, payload, now) for number, payload in busy.items()]
    world.idle = {project: 0}
    world.moves = []
    world.events = real_events.events(records, project=project, zone=zone)
    world.needs = []
    world.banner = None
    return world
