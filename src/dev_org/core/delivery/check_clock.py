"""The local checks' clock and the machine's load while they run (issue #3211).

A delivery has a fixed budget; its local checks share one machine with
other lanes. This file names the machine's load for the trace, so check
time grown from load can be told apart from check time grown from tests,
and the point past which a delivery skips the rest of its local run and
leaves the full suite to CI rather than ending as a red ``partial``.
"""

from __future__ import annotations

import os

#: The share of the delivery's budget after which no further local check
#: starts: past 20 of 30 minutes, CI runs the checks instead (issue #3211).
CHECKS_CUTOFF_SHARE = 2 / 3


def machine_load() -> dict[str, float] | None:
    """The machine's one-, five- and fifteen-minute load and its processors, or None."""
    try:
        one, five, fifteen = os.getloadavg()
    except OSError:
        return None
    return {"load_1m": one, "load_5m": five, "load_15m": fifteen, "cpus": float(os.cpu_count() or 0)}


def checks_deadline(started: float, budget_s: int) -> float:
    """The monotonic time past which a delivery started at ``started`` runs no more local checks."""
    return started + budget_s * CHECKS_CUTOFF_SHARE


def skipped_check(command: str) -> dict[str, object]:
    """The result of a check left to CI because the delivery's time ran short."""
    return {
        "command": command,
        "passed": True,
        "skipped": True,
        "elapsed_s": 0,
        "tail": ["skipped: the delivery is past its local check time; CI runs this check"],
    }


def steps_of(results: list[object]) -> list[dict[str, object]]:
    """Each check's command, time, load and whether it was skipped, for the trace."""
    keys = ("command", "elapsed_s", "load", "skipped")
    return [{key: item.get(key) for key in keys} for item in results if isinstance(item, dict)]
