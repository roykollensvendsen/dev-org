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
from dev_org.tui import board_order
from dev_org.tui.trace_fold import TraceFold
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
    return busy_lanes(TraceFold().add(records), now=now, closed=closed, live=live)


def busy_lanes(
    kept: TraceFold,
    *,
    now: datetime | None = None,
    closed: Collection[int] = (),
    live: Collection[int] = (),
) -> dict[int, dict[str, object]]:
    """The busy lanes as :func:`running` tells them, from figures already kept (issue #5215)."""
    return {
        number: payload
        for number, payload in kept.open.items()
        if number not in closed and (number in live or not _silent(kept.last.get(number), now))
    }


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


def build(
    records: list[dict[str, object]],
    *,
    now: datetime,
    project: str = "dev-org",
    lanes: int = 0,
    zone: tzinfo | None = None,
) -> World:
    """The world of these records alone, as :func:`from_kept` builds it."""
    return from_kept(TraceFold().add(records), now=now, project=project, lanes=lanes, zone=zone)


def from_kept(
    kept: TraceFold,
    *,
    now: datetime,
    project: str = "dev-org",
    lanes: int = 0,
    zone: tzinfo | None = None,
) -> World:
    """A world whose every figure comes from the trace; nothing is made up or random.

    Every time is shown in ``zone``; None means the machine's own local zone,
    whatever zone ``now`` was given in (issue #1338). ``kept`` holds the figures
    already read from the trace's records (issue #5215).
    """
    zone = zone or now.astimezone().tzinfo
    world = World.__new__(World)
    world.real = True
    world.rng = random.SystemRandom()  # only the owner's actions draw on it; the figures never do
    local = now.astimezone(zone)
    world.clock = local.hour * 60 + local.minute
    world.places = {}
    busy = busy_lanes(kept, now=now)
    world.machines = [Machine("hub", "this machine", lanes, busy=len(busy))]
    hub = Hub(
        project,
        "hub",
        "this machine",
        "",
        lanes,
        0.0,
        0.0,
        "",
        merged_today(kept.outcomes, now=now, zone=zone),
    )
    world.hubs = [hub]
    waiting = [
        _waiting_issue(project, number, payload)
        for number, payload in kept.skipped.items()
        if number not in busy
    ]
    world.issues = waiting + [_running_issue(project, number, payload) for number, payload in busy.items()]
    world.sessions = [_session(project, number, payload, now) for number, payload in busy.items()]
    world.idle = {project: 0}
    world.moves = []
    world.events = kept.events.rows(project=project, zone=zone)
    world.needs = []
    world.banner = None
    return world
