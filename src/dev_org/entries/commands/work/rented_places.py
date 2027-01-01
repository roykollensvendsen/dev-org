"""Ask whether a rented place can take one more delivery now (issue #3084).

``[lanes.trajrl]`` asks for lanes; the ``[trajrl]`` table says everything
about running there. It is the table ``dev-org deliver --place trajrl``
reads, and the checks here are the ones that command makes, so a lane and a
delivery started by hand can never disagree about the settings.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.service.delivery import engine_facts
from dev_org.service.delivery.attempts import run as attempt_run
from dev_org.service.delivery.attempts import trajrl_checks, trajrl_place

if TYPE_CHECKING:
    import types
    from collections.abc import Callable

#: How long a place stays closed after a refusal, in seconds.
CLOSED_S = 10 * 60


def runs_away_from_the_hub(engine: str) -> bool:
    """Whether ``engine`` may run on a rented machine: known, and not on the owner's login."""
    spec = engine_facts.lookup(engine)
    return spec is not None and not spec.own_login


def refusal(place: str, engine: str, seams: types.ModuleType) -> str:
    """Why ``place`` takes no delivery now, or nothing when it does; it rents nothing.

    ``seams`` is the delivery wiring the caller composed, which the checks read.
    """
    args = argparse.Namespace(engine=engine, place=place)
    checks = attempt_run.place_checks(seams, args, external_id="")
    return next((check.found for check in checks if check.state == trajrl_checks.STOPS), "")


@dataclass
class PlaceGate:
    """Whether a lane at one place may start a delivery, asked before an issue is picked.

    A refusal is traced and closes the place for a while, so it never fails a
    delivery, and no delivery runs on the hub instead (ADR-DEV-024).
    """

    place: str
    engine: str
    seams: types.ModuleType
    on_event: Callable[[str, dict[str, object]], None]
    clock: Callable[[], float] = time.monotonic
    _closed_until: float | None = field(default=None, init=False)

    def may_start(self) -> bool:
        """Whether every check a real run makes before it rents passes now."""
        if self._closed_until is not None and self.clock() < self._closed_until:
            return False
        why = refusal(self.place, self.engine, self.seams)
        if not why:
            return True
        self._closed_until = self.clock() + CLOSED_S
        self.on_event("place.refused", {"place": self.place, "why": why, "closed_s": CLOSED_S})
        return False


#: The places a lane can be on; any other name is refused, never run on the hub.
PLACES = (trajrl_place.NAME,)

__all__ = ["CLOSED_S", "PLACES", "PlaceGate", "refusal", "runs_away_from_the_hub"]
