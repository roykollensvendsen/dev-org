"""The loop's lanes on rented places, beside the hub's own (issues #2575 and #3084).

A lane on a rented place is named ``<engine>@<place>``, so the core counts it
like any other lane and never learns what a machine is (ADR-DEV-012). Its
delivery is the one ``dev-org deliver --place <place>`` runs: it rents its own
machine and gives it back (ADR-DEV-042). The hub's memory rule bounds the
hub's own lanes only: a delivery on a rented machine uses none of the hub's
room while its engine works.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.attempt_claim import pid_alive
from dev_org.entries.commands.work import rented_places
from dev_org.foundation.state.trace_records import rented_rows
from dev_org.service import settings
from dev_org.service.delivery import engine_facts
from dev_org.service.delivery.attempts import trajrl_machines, trajrl_place

if TYPE_CHECKING:
    import types
    from collections.abc import Callable, Mapping, Sized

    from dev_org.core.board.loop.limits import Places

    type OnEvent = Callable[[str, dict[str, object]], None]


def lane_name(engine: str, place: str) -> str:
    """The name the loop counts a place's lanes of one engine under."""
    return f"{engine}@{place}"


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
    """One engine's lanes at one rented place, and the gate that opens them."""

    engine: str
    count: int
    gate: rented_places.PlaceGate


@dataclass
class RentedLanes:
    """Every rented lane the settings ask for, and the place each delivery is at."""

    lanes: dict[str, RentedLane]
    hub: HubRoom = field(default_factory=HubRoom)
    _places: dict[str, str] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        """The lane count per lane name, as the core counts them."""
        return {name: lane.count for name, lane in self.lanes.items()}

    def may_start(self, name: str) -> bool:
        """Whether a delivery may start on the lane ``name``: at its place, or on the hub."""
        lane = self.lanes.get(name)
        return self.hub.has_room() if lane is None else lane.gate.may_start()

    def assign(self, issue: str, name: str) -> None:
        """Note where the started issue runs: at its lane's place, or in the hub's room."""
        lane = self.lanes.get(name)
        if lane is None:
            self.hub.running.add(issue)
        else:
            self._places[issue] = lane.gate.place

    def release(self, issue: str) -> None:
        """Free what the issue held, however its delivery ended."""
        self.hub.running.discard(issue)
        self._places.pop(issue, None)

    def place_of(self, issue: str) -> str | None:
        """The rented place the issue is delivered at, or None for a delivery on the hub."""
        return self._places.get(issue)

    def with_places(self, places: Callable[[], Places], held: Callable[[], Sized]) -> Callable[[], Places]:
        """Keep the hub's rule for the hub's lanes, and give the loop the rented lanes on top."""
        self.hub.places, self.hub.held = places, held

        def together() -> Places:
            hub = places()
            return replace(hub, count=max(1, hub.count) + sum(self.counts().values()))

        return together


def _place_lanes(
    name: str, engines: Mapping[str, int], on_event: OnEvent, seams: types.ModuleType
) -> list[RentedLane]:
    """One place's lanes; a place or engine that cannot be used is traced and gets none."""
    if name not in rented_places.PLACES:
        known = ", ".join(rented_places.PLACES)
        on_event("place.refused", {"place": name, "why": f"no such place; dev-org rents at {known}"})
        return []
    lanes = []
    for engine, count in engines.items():
        if rented_places.runs_away_from_the_hub(engine):
            lanes.append(RentedLane(engine, count, rented_places.PlaceGate(name, engine, seams, on_event)))
        else:
            why = f"{engine} is unknown or runs on the owner's login, which never leaves the hub"
            on_event("place.refused", {"place": name, "why": why})
    return lanes


def give_back_left(
    events: list[dict[str, object]], on_event: OnEvent, alive: Callable[[int], bool] = pid_alive
) -> None:
    """Give back the TrajRL machines a process that died left running and billed."""
    name = trajrl_place.NAME
    left = rented_rows.left_behind(events, name, alive)
    if not left:
        return
    try:
        driver = trajrl_place.driver(settings.settings_table(name))
    except trajrl_place.PlaceRefused as error:
        for machine in left:
            on_event("place.return_failed", {"place": name, "machine": machine, "why": str(error)})
        return
    trajrl_machines.give_back(left, name, driver, on_event)


def from_settings(
    on_event: OnEvent, events: Callable[[], list[dict[str, object]]], seams: types.ModuleType
) -> RentedLanes | None:
    """The rented lanes the ``[lanes.<place>]`` tables ask for, or None when they ask for none.

    ``seams`` is the delivery wiring the caller composed; each place's gate checks with it.
    """
    asked = engine_facts.place_lane_counts(settings.settings_table("lanes"))
    lanes = [lane for name, engines in asked.items() for lane in _place_lanes(name, engines, on_event, seams)]
    if not lanes:
        return None
    give_back_left(events(), on_event)
    return RentedLanes({lane_name(lane.engine, lane.gate.place): lane for lane in lanes})


__all__ = ["HubRoom", "RentedLane", "RentedLanes", "from_settings", "give_back_left", "lane_name"]
