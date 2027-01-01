"""How many test processes the local check runs, and why (issue #4113).

Each delivery's check used half the machine's cores whatever else ran, so
four deliveries at once loaded 12 cores to 26. The count now follows the
lanes the loop runs: the cores divided by the lanes, at least one. The
owner's ``DEVORG_TEST_WORKERS`` still wins when it names a positive count.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org.core.board.loop.limits import LimitsError, lanes_for, test_workers_for
from dev_org.service import settings
from dev_org.service.loop.loop_control import machine_room

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The owner's override of the worker count.
WORKERS_ENV = "DEVORG_TEST_WORKERS"


def loop_lanes() -> int:
    """The lanes the loop runs on this machine, from its lane limits; 2 when they cannot be read."""
    try:
        limits = settings.load_limits()
    except LimitsError:
        return 2
    return lanes_for(machine_room.places(limits)(), limits.running_at_once)


def chosen(
    environ: Mapping[str, str], cores: int | None, lanes: Callable[[], int] = loop_lanes
) -> tuple[int, str]:
    """The worker count and the reason for it, for the pytest gate and the check's output."""
    named = environ.get(WORKERS_ENV, "").strip()
    if named.isdigit() and int(named) > 0:
        return int(named), f"set by {WORKERS_ENV}"
    count = cores or 1
    running = lanes()
    return test_workers_for(count, running), f"{count} cores shared by {running} lane(s)"


def line(workers: int, reason: str) -> str:
    """The check's output line naming the worker count and its reason."""
    return f"test workers: {workers} ({reason})"


def current() -> tuple[int, str]:
    """The worker count and reason for this process's environment and machine."""
    return chosen(os.environ, os.cpu_count())
