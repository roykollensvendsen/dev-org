"""Run a slow upkeep step with a time bound (issue #3174).

The split proposal waits on GitHub and on a model, and once ran more than
six minutes. Here a step runs on its own thread and the caller waits at
most ``bound_s``: a step that has not ended by then is left to finish on
its own, and the caller hears that it was cut short. While that step is
still running, the next call starts no second copy beside it.
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The longest the loop waits on the split proposal before it moves on.
SPLIT_BOUND_S = 120.0

#: What a bounded run says: the step ended, was cut short, or still ran from before.
ENDED, CUT_SHORT, STILL_RUNNING = "ended", "cut_short", "still_running"


class BoundedStep:
    """One step run with a time bound, never two copies at once."""

    def __init__(self) -> None:
        """Start with no step running."""
        self._running: Future[object] | None = None

    def run(self, step: Callable[[], object], bound_s: float) -> tuple[str, object]:
        """Run ``step``, waiting at most ``bound_s``; return how it went, and its result.

        A raise from a step that ended in time is raised again here.
        """
        if self._running is not None and not self._running.done():
            return STILL_RUNNING, None
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dev-org-bounded-step")
        future = pool.submit(step)
        self._running = future
        try:
            if not wait([future], timeout=bound_s).done:
                return CUT_SHORT, None
            return ENDED, future.result()
        finally:
            pool.shutdown(wait=False)


__all__ = ["CUT_SHORT", "ENDED", "SPLIT_BOUND_S", "STILL_RUNNING", "BoundedStep"]
