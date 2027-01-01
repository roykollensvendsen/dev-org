"""Say when the machine is too short of memory or too busy to start a delivery (issue #4114).

On 25 December four lanes left 10 of 31 GB free at a load of 26 on 12 cores.
This guard reads the free memory and the one-minute load; the core's
:func:`dev_org.model.machines.places.lane_hold` decides whether a lane waits. How the
machine is read stays here, outside ``core/`` (ADR-DEV-012).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org.adapters.machines.runtime.capacity import _cores, _free_memory
from dev_org.model.machines.places import MachineLoad, lane_hold

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.machines.places import Limits


def read_load() -> MachineLoad:
    """Read the real machine's free memory, one-minute load and cores."""
    try:
        load = os.getloadavg()[0]
    except OSError:  # a machine without a load average counts as idle
        load = 0.0
    return MachineLoad(free_memory=_free_memory(), load_1m=load, cores=_cores())


def machine_guard(
    limits: Limits, read: Callable[[], MachineLoad] = read_load
) -> Callable[[], dict[str, object] | None]:
    """A hook that gives the ``loop.lane_held`` payload while the machine is too full."""
    return lambda: lane_hold(read(), limits)
