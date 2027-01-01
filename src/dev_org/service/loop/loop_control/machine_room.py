"""The one place a command asks how much room this machine has (issue #3412).

Commands never import ``dev_org.adapters.machines.runtime`` themselves (epic #3322). This front
door fills in the work folder, so a caller passes only the limits and what is
already running. The measuring itself stays in ``dev_org.adapters.machines.runtime``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.machines.runtime.capacity import InFlight, machine_places, with_draining
from dev_org.adapters.machines.runtime.disk_guard import MIN_FREE_BYTES, database_folder, disk_guard
from dev_org.adapters.machines.runtime.machine_load import machine_guard
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board.loop.limits import Limits, Places

__all__ = ["InFlight", "low_disk_check", "machine_full_check", "places", "with_draining"]


def places(limits: Limits | None = None, in_flight: Callable[[], int] = lambda: 0) -> Callable[[], Places]:
    """A hook that counts the deliveries the machine has room for under the work folder."""
    return machine_places(forms.work_dir(), limits, in_flight)


def low_disk_check(minimum: int = MIN_FREE_BYTES) -> Callable[[], dict[str, object] | None]:
    """A hook that gives the ``disk.low`` payload when the work, state, temporary or database disk runs low.

    ``minimum`` is the free room in bytes below which no attempt starts: the
    ``free_disk_floor`` of the ``[limits]`` table (issue #5092).
    """
    return disk_guard(forms.work_dir(), database=database_folder(), minimum=minimum, state=forms.state_dir())


def machine_full_check(limits: Limits) -> Callable[[], dict[str, object] | None]:
    """A hook that gives the ``loop.lane_held`` payload while memory is short or the load high."""
    return machine_guard(limits)
