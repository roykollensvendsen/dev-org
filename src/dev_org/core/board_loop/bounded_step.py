"""Run a slow upkeep step with a time bound (issue #3174).

The split proposal waits on GitHub and on a model, and once ran more than
six minutes. Here a step runs on its own thread and the caller waits at
most ``bound_s``: a step that has not ended by then is left to finish on
its own, and the caller hears that it was cut short. While that step is
still running, the next call starts no second copy beside it.

The step runs on a daemon thread (issue #5731). A pool thread is joined when
Python exits, so a cut-short step once kept a stopped loop alive for minutes.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, wait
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
        future: Future[object] = Future()
        self._running = future
        threading.Thread(target=_fill, args=(future, step), name="dev-org-bounded-step", daemon=True).start()
        if not wait([future], timeout=bound_s).done:
            return CUT_SHORT, None
        return ENDED, future.result()


def _fill(future: Future[object], step: Callable[[], object]) -> None:
    """Run ``step`` and put its result, or its raise, in ``future``.

    A raise goes to the caller through ``future``, and is raised again here
    so the thread's report also writes it in the loop's log.
    """
    future.set_running_or_notify_cancel()
    try:
        result = step()
    except Exception as error:
        future.set_exception(error)
        raise
    future.set_result(result)


__all__ = ["CUT_SHORT", "ENDED", "SPLIT_BOUND_S", "STILL_RUNNING", "BoundedStep"]
