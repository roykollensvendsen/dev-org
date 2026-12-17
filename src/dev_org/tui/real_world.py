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
import re
from datetime import datetime, timedelta, tzinfo

from dev_org.core import flow_hourly
from dev_org.tui import real_events
from dev_org.tui.world import Hub, Issue, Machine, Session, World


def issue_number(external_id: object) -> int | None:
    """The number in an issue's id, ``GH-1239`` or ``#1239`` alike, else None."""
    found = re.search(r"(\d+)$", str(external_id or ""))
    return int(found.group(1)) if found else None


def merged_today(records: list[dict[str, object]], *, now: datetime, zone: tzinfo | None = None) -> int:
    """Pull requests merged since local midnight, counted by ``flow --hourly``'s own buckets."""
    local = now.astimezone(zone)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = flow_hourly.buckets(records, since=midnight, now=now, width=timedelta(hours=1), zone=zone)
    return sum(row.merged for row in rows)


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


#: The loop's trace marks a delivery's start with ``loop.picked``; ``delivery.started``
#: is the event store's name for it, kept for traces that carry it.
STARTS = ("loop.picked", "delivery.started")
#: ``loop.delivered`` ends a delivery that stopped before ``delivery.ended`` was written.
ENDS = ("delivery.ended", "loop.delivered")


def running(records: list[dict[str, object]]) -> dict[int, dict[str, object]]:
    """The deliveries that started and have not ended, by issue number: the busy lanes.

    Each payload also carries ``picked_at``, the start's own time, and the
    ``engine`` the loop's ``loop.engine_chosen`` named after the pick (issue #1387).
    """
    open_: dict[int, dict[str, object]] = {}
    for record in records:
        number = issue_number(_payload(record).get("external_id"))
        if number is None:
            continue
        if record.get("event_type") in STARTS:
            open_[number] = {**_payload(record), "picked_at": record.get("occurred_at")}
        elif record.get("event_type") == "loop.engine_chosen" and number in open_:
            open_[number]["engine"] = _payload(record).get("engine")
        elif record.get("event_type") in ENDS:
            open_.pop(number, None)
    return open_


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


def _priority(payload: dict[str, object]) -> int:
    raw = str(payload.get("priority") or "").lstrip("Pp")
    return int(raw) if raw.isdigit() else 2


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
    local = now.astimezone(zone)
    world.clock = local.hour * 60 + local.minute
    world.places = {}
    busy = running(records)
    world.machines = [Machine("hub", "this machine", lanes, busy=len(busy))]
    hub = Hub(
        project, "hub", "this machine", "", lanes, 0.0, 0.0, "", merged_today(records, now=now, zone=zone)
    )
    world.hubs = [hub]
    world.issues = []
    for number, payload in skipped(records).items():
        if number in busy:
            continue
        reason = str(payload.get("reason") or "")
        world.issues.append(
            Issue(
                project,
                number,
                str(payload.get("title") or ""),
                "waiting",
                prio=_priority(payload),
                why=reason,
            )
        )
    world.sessions = []
    for number, payload in busy.items():
        title = str(payload.get("title") or "")
        world.issues.append(Issue(project, number, title, "running", prio=_priority(payload)))
        lane = str(payload.get("lane") or "a")
        world.sessions.append(
            Session(
                project,
                number,
                "hub",
                "this machine",
                lane,
                str(payload.get("engine") or ""),
                minutes=minutes_since(payload.get("picked_at"), now),
            )
        )
    world.idle = {project: 0}
    world.moves = []
    world.events = real_events.events(records, project=project, zone=zone)
    world.needs = []
    world.banner = None
    return world
