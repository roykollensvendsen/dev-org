"""Gives back the TrajRL machines nobody else will end (issues #3084 and #6662).

The trace rows that say which machines run now are read in
``dev_org.foundation.state.trace_records.rented_rows`` (issue #6439). This module ends the
machines a dead process left, when the next loop starts, and builds the sweep
that ends a machine with no row at all, at each look.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.sandbox.trajrl_adapter import machine_mark
from dev_org.adapters.machines.providers.unrecorded_sweep import UnrecordedSweep
from dev_org.foundation.state.trace_records.rented_rows import NAME, RETURN_FAILED, RETURNED
from dev_org.service import settings
from dev_org.service.delivery.attempts import trajrl_place

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable

    from dev_org.adapters.machines.providers.sandbox_io import SandboxIO


def give_back(
    machines: Iterable[str], place: str, driver: SandboxIO, on_event: Callable[[str, dict[str, object]], None]
) -> None:
    """End each machine; one that does not end stays listed, because it still costs money."""
    for name in machines:
        payload: dict[str, object] = {"place": place, "machine": name}
        try:
            if name in driver.live(prefix=name):
                driver.end(name)
        except Exception as error:  # noqa: BLE001 - one machine that does not end must not stop the loop
            on_event(RETURN_FAILED, {**payload, "why": str(error)})
        else:
            on_event(RETURNED, {**payload, "why": "left by a process that is gone"})


def _driver() -> SandboxIO | None:
    """What lists and ends machines at TrajRL; None when the settings have no ``[trajrl]`` table."""
    table = settings.settings_table(NAME)
    return trajrl_place.driver(table) if table else None


def unrecorded_sweep(rented_at: Callable[[str], Collection[str]]) -> UnrecordedSweep:
    """The sweep of TrajRL's machines with no record; ``rented_at`` gives the names recorded at a place."""
    return UnrecordedSweep(
        place=NAME, mark=machine_mark(), open_provider=_driver, recorded=lambda: rented_at(NAME)
    )


__all__ = ["give_back", "unrecorded_sweep"]
