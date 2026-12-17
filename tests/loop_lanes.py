"""Let a loop test wait for the lanes the last look started (issue #1381, issue #1395).

A delivery runs on its own lane thread. On a loaded runner the loop's next
look could come before that thread finished, so an issue read as still
running instead of delivered, retried or parked. A test's pause between looks
joins the lanes first, so every look sees the state the last one left.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The loop names each lane thread ``dev-org-lane-<lane>``.
_LANE_PREFIX = "dev-org-lane-"
#: How long one lane may take before the pause gives up on it.
_JOIN_TIMEOUT_S = 10.0


def wait_for_lanes(_seconds: float = 0.0) -> None:
    """Join every lane thread still running; usable as the loop's own ``sleep``."""
    here = threading.current_thread()
    for thread in threading.enumerate():
        if thread is not here and thread.name.startswith(_LANE_PREFIX):
            thread.join(timeout=_JOIN_TIMEOUT_S)


def then(sleep: Callable[[float], object]) -> Callable[[float], None]:
    """A pause that waits for the lanes, then calls ``sleep`` (a recorder, say)."""

    def pause(seconds: float) -> None:
        wait_for_lanes()
        sleep(seconds)

    return pause
