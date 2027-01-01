"""Which TrajRL machines run now, read from the trace (issues #3084 and #6439).

A delivery writes a row when its machine is rented and one when it is gone.
The machines with only the first row still run and still cost money. These
rows sit with the trace readers rather than in the delivery package, so the
machine choice can read them without importing delivery.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The rented place's name, as ``--place`` and the trace rows spell it.
NAME = "trajrl"
RENTED = "place.rented"
RETURNED = "place.returned"
#: A machine that could not be ended, and a place whose machines could not be read.
RETURN_FAILED = "place.return_failed"
UNREAD = "place.unread"


def rented_row(place: str, machine: str, external_id: str) -> dict[str, object]:
    """The row for a machine rented now; the process id tells a dead process's machines apart."""
    payload = {"place": place, "machine": machine, "external_id": external_id, "pid": os.getpid()}
    return {"event_type": RENTED, "payload": payload}


def returned_row(place: str, machine: str, why: str) -> dict[str, object]:
    """The row for a machine that is gone, and why."""
    return {"event_type": RETURNED, "payload": {"place": place, "machine": machine, "why": why}}


def open_machines(events: Iterable[Mapping[str, object]], place: str) -> dict[str, dict[str, object]]:
    """The machines ``place`` has now, by name, from the trace's rents and returns."""
    found: dict[str, dict[str, object]] = {}
    for event in events:
        payload = event.get("payload")
        if not isinstance(payload, dict) or payload.get("place") != place:
            continue
        name = str(payload.get("machine", ""))
        if event.get("event_type") == RENTED:
            found[name] = payload
        elif event.get("event_type") == RETURNED:
            found.pop(name, None)
    return found


def left_behind(
    events: Iterable[Mapping[str, object]], place: str, alive: Callable[[int], bool]
) -> list[str]:
    """The machines whose process is gone, so nobody else will end them."""
    machines = open_machines(events, place)
    return [name for name, rented in machines.items() if not alive(int(str(rented.get("pid", 0))))]


__all__ = [
    "NAME",
    "RENTED",
    "RETURNED",
    "RETURN_FAILED",
    "UNREAD",
    "left_behind",
    "open_machines",
    "rented_row",
    "returned_row",
]
