"""The loop's lanes on rented places, beside the hub's own (issue #2575).

A lane on a rented place is named ``<engine>@<place>``, so the core counts it
like any other lane and never learns what a machine is (ADR-DEV-012). The
hub's memory rule bounds the hub's own lanes only: a delivery on a rented
machine uses none of the hub's room while its engine works.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.agents import engine_settings
from dev_org.commands import rented_places
from dev_org.core.attempt_claim import pid_alive
from dev_org.providers.spend import Reservation
from dev_org.runtime.rented_pool import RentedPool

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sized

    from dev_org.core.limits import Limits, Places

    type OnEvent = Callable[[str, dict[str, object]], None]


def lane_name(engine: str, place: str) -> str:
    """The name the loop counts a place's lanes of one engine under."""
    return f"{engine}@{place}"


def open_machines(events: Iterable[Mapping[str, object]], place: str) -> dict[str, dict[str, object]]:
    """The machines ``place`` has now, by name, from the trace's rents and returns."""
    found: dict[str, dict[str, object]] = {}
    for event in events:
        payload = event.get("payload")
        if not isinstance(payload, dict) or payload.get("place") != place:
            continue
        name = str(payload.get("machine", ""))
        if event.get("event_type") == "place.rented":
            found[name] = payload
        elif event.get("event_type") == "place.returned":
            found.pop(name, None)
    return found


@dataclass
class HubRoom:
    """The hub's own lanes under the hub's memory rule, counted from assignment to end."""

    running: set[str] = field(default_factory=set)
    places: Callable[[], Places] | None = None
    held: Callable[[], Sized] = tuple

    def has_room(self) -> bool:
        """Whether the hub's machine holds one more; its draining deliveries count too."""
        if self.places is None:
            return True
        return len(self.running) + len(self.held()) < max(1, self.places().count)


@dataclass(frozen=True)
class RentedLane:
    """One engine's lanes at one rented place."""

    engine: str
    count: int
    place: rented_places.RentedPlace
    pool: RentedPool


@dataclass
class RentedLanes:
    """Every rented lane the settings ask for, and the machine each delivery got."""

    lanes: dict[str, RentedLane]
    on_event: OnEvent
    hub: HubRoom = field(default_factory=HubRoom)
    _rooms: dict[str, tuple[RentedLane, str | None]] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        """The lane count per lane name, as the core counts them."""
        return {name: lane.count for name, lane in self.lanes.items()}

    def may_start(self, name: str) -> bool:
        """Whether a delivery may start on the lane ``name``: at its place, or on the hub."""
        lane = self.lanes.get(name)
        return self.hub.has_room() if lane is None else lane.pool.has_room()

    def assign(self, issue: str, name: str) -> None:
        """Give the started issue its machine, or its room on the hub."""
        lane = self.lanes.get(name)
        if lane is None:
            self.hub.running.add(issue)
        else:
            self._rooms[issue] = (lane, lane.pool.claim(issue))

    def release(self, issue: str) -> None:
        """Free what the issue held, however its delivery ended."""
        self.hub.running.discard(issue)
        held = self._rooms.pop(issue, None)
        if held is not None:
            held[0].pool.release(issue)

    def room_of(self, issue: str) -> rented_places.RentedRoom | None:
        """The issue's rented machine, or None for a delivery on the hub.

        A machine lost between the look and the start fails the delivery; it
        never runs on the hub instead.
        """
        held = self._rooms.get(issue)
        if held is None:
            return None
        lane, machine = held
        if machine is None:
            msg = f"no machine at {lane.place.offer.place} had room left for issue {issue}"
            raise RuntimeError(msg)
        return rented_places.RentedRoom(lane.place, machine, lane.engine, self.on_event)

    def pools(self) -> list[RentedPool]:
        """Each place's pool once, whatever number of engines share it."""
        return list({id(lane.pool): lane.pool for lane in self.lanes.values()}.values())

    def with_places(self, places: Callable[[], Places], held: Callable[[], Sized]) -> Callable[[], Places]:
        """Keep the hub's rule for the hub's lanes, and give the loop the rented lanes on top."""
        self.hub.places, self.hub.held = places, held

        def together() -> Places:
            hub = places()
            return replace(hub, count=max(1, hub.count) + sum(self.counts().values()))

        return together

    def ticking(self, tick: Callable[[], None]) -> Callable[[], None]:
        """The loop's tick, giving back idle machines on the same beat."""

        def both() -> None:
            for pool in self.pools():
                pool.tick()
            tick()

        return both

    def close(self) -> None:
        """Give back every machine at the loop's end."""
        for pool in self.pools():
            pool.close()

    def give_back_left(self, events: list[dict[str, object]], alive: Callable[[int], bool]) -> None:
        """Give back the machines a loop that died left running and billed."""
        for pool in self.pools():
            for name, rented in open_machines(events, pool.offer.place).items():
                if not alive(int(str(rented.get("pid", 0)))):
                    pool.give_back_left(name, _reservation(rented))


def _reservation(rented: Mapping[str, object]) -> Reservation:
    return Reservation(
        key=str(rented["key"]),
        backend=str(rented["backend"]),
        day=str(rented["day"]),
        reserved_usd=Decimal(str(rented["reserved_usd"])),
    )


def _place_lanes(
    name: str, engines: Mapping[str, int], on_event: OnEvent, limits: Limits
) -> list[RentedLane]:
    """One place's lanes; a place or engine that cannot be used is traced and gets none."""
    table = settings.settings_table("places").get(name)
    try:
        place = rented_places.open_place(name, table if isinstance(table, dict) else {}, limits)
    except ValueError as error:
        on_event("place.refused", {"place": name, "why": str(error)})
        return []
    pool = RentedPool(offer=place.offer, sandbox=place.sandbox, money=place.money, on_event=on_event)
    lanes = []
    for engine, count in engines.items():
        if rented_places.runs_away_from_the_hub(engine):
            lanes.append(RentedLane(engine, count, place, pool))
        else:
            why = f"{engine} is unknown or runs on the owner's login, which never leaves the hub"
            on_event("place.refused", {"place": name, "why": why})
    return lanes


def from_settings(on_event: OnEvent, events: Callable[[], list[dict[str, object]]]) -> RentedLanes | None:
    """The rented lanes the ``[lanes.<place>]`` tables ask for, or None when they ask for none."""
    asked = engine_settings.place_lane_counts(settings.settings_table("lanes"))
    if not asked:
        return None

    def traced(kind: str, payload: dict[str, object]) -> None:
        on_event(kind, {**payload, "pid": os.getpid()})  # tells a dead loop's machines apart

    limits = settings.load_limits()
    lanes = [lane for name, engines in asked.items() for lane in _place_lanes(name, engines, traced, limits)]
    if not lanes:
        return None
    rented = RentedLanes({lane_name(lane.engine, lane.place.offer.place): lane for lane in lanes}, on_event)
    rented.give_back_left(events(), pid_alive)
    return rented


__all__ = ["HubRoom", "RentedLane", "RentedLanes", "from_settings", "lane_name", "open_machines"]
