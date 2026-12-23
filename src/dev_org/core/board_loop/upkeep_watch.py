"""Look at the board while the slow upkeep runs (issue #2542).

A round's upkeep (the merge pass with its waits on CI, split and
escalation) can take many minutes. A lane that frees meanwhile used to
stand empty until the next round. Here the upkeep runs on its own thread
while the loop's thread keeps watch: when a lane frees, or a minute has
almost passed since the last look with a lane free, it looks at the board
again. A stop request ends the watch at the next poll, without waiting for
the upkeep to finish (issue #3142).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: How often the watch asks whether a look is due while the upkeep runs.
WATCH_POLL_S = 2.0
#: How old the last look may grow with a lane free: a minute, less room for one poll.
MAX_LOOK_GAP_S = 55.0


def _never() -> bool:
    return False


@dataclass(frozen=True)
class UpkeepWatch:
    """What the watch needs from the loop: its look, whether one is due, and whether to stop.

    ``look`` returns how many deliveries it started. ``look_due`` is asked
    with the longest gap allowed since the last look. ``stopping`` says a
    stop was asked for: the watch then neither looks nor waits any longer.
    """

    look: Callable[[], int]
    look_due: Callable[[float], bool]
    poll_s: float = WATCH_POLL_S
    max_gap_s: float = MAX_LOOK_GAP_S
    stopping: Callable[[], bool] = _never


def run_upkeep_watching(upkeep: Callable[[], None], watch: UpkeepWatch) -> int:
    """Run ``upkeep`` on a thread, look at the board while it runs, and count the starts.

    An exception from the upkeep is raised again here once it has ended,
    so the caller sees it as if the upkeep had run inline. When a stop is
    asked for, this returns at the next poll and leaves the upkeep to end
    on its own thread, so the stop is not held up by a long merge pass.
    """
    started = 0
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dev-org-upkeep")
    future = pool.submit(upkeep)
    try:
        while not wait([future], timeout=watch.poll_s).done:
            if watch.stopping():
                return started
            if watch.look_due(watch.max_gap_s):
                started += watch.look()
        future.result()
    finally:
        pool.shutdown(wait=False)
    return started


__all__ = ["MAX_LOOK_GAP_S", "WATCH_POLL_S", "UpkeepWatch", "run_upkeep_watching"]
