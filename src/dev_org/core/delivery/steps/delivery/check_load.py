"""The machine's load while a delivery's local check ran (issue #3264).

Each check step's record carries the one-, five- and fifteen-minute load
average read as the step ends, so a slow check can be told apart from a
busy machine in the trace.
"""

from __future__ import annotations

import os
from collections.abc import Callable

LoadReader = Callable[[], tuple[float, float, float]]


def machine_load(read: LoadReader = os.getloadavg) -> dict[str, float]:
    """The one-, five- and fifteen-minute load, rounded; empty where the system has none."""
    try:
        one, five, fifteen = read()
    except OSError:
        return {}
    return {"load_1m": round(one, 2), "load_5m": round(five, 2), "load_15m": round(fifteen, 2)}


STEP_FIELDS = ("command", "elapsed_s", "load_1m", "load_5m", "load_15m")


def step_times(results: list[object]) -> list[dict[str, object]]:
    """Each check step's command, time and machine load, for the trace."""
    return [_step(item) for item in results if isinstance(item, dict)]


def _step(item: dict[str, object]) -> dict[str, object]:
    return {key: item[key] for key in STEP_FIELDS if key in item}
