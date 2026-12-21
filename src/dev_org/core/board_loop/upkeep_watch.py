"""Look at the board while the slow upkeep runs (issue #2542).

A round's upkeep (the merge pass with its waits on CI, split and
escalation) can take many minutes. A lane that frees meanwhile used to
stand empty until the next round. Here the upkeep runs on its own thread
while the loop's thread keeps watch: when a lane frees, or a minute has
passed since the last look with a lane free, it looks at the board again.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: How often the watch checks for a freed lane while the upkeep runs.
WATCH_POLL_S = 5.0
#: The longest a free lane waits for a look while the upkeep runs.
MAX_LOOK_GAP_S = 60.0


@dataclass(frozen=True)
class UpkeepWatch:
    """What the watch needs from the loop: its clock, its lanes, its look.

    ``freed`` counts the lanes that freed and are not filled again yet.
    """

    freed: Callable[[], int]
    lane_free: Callable[[], bool]
    look: Callable[[], object]
    clock: Callable[[], float]
    poll_s: float = WATCH_POLL_S
    max_gap_s: float = MAX_LOOK_GAP_S


def run_upkeep_watching(upkeep: Callable[[], None], watch: UpkeepWatch) -> None:
    """Run ``upkeep`` on a thread and look at the board while it runs.

    An exception from the upkeep is raised again here once it has ended,
    so the caller sees it as if the upkeep had run inline.
    """
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="dev-org-upkeep") as pool:
        future = pool.submit(upkeep)
        last_freed, last_look = 0, watch.clock()
        while not wait([future], timeout=watch.poll_s).done:
            freed = watch.freed()
            if _due(watch, freed=freed, last_freed=last_freed, last_look=last_look):
                watch.look()
                last_look = watch.clock()
                freed = watch.freed()
            last_freed = freed
        future.result()


def _due(watch: UpkeepWatch, *, freed: int, last_freed: int, last_look: float) -> bool:
    """A lane is free, and the unfilled frees changed since the last check or a minute passed."""
    if not watch.lane_free():
        return False
    return (freed > 0 and freed != last_freed) or watch.clock() - last_look >= watch.max_gap_s


__all__ = ["MAX_LOOK_GAP_S", "WATCH_POLL_S", "UpkeepWatch", "run_upkeep_watching"]
