"""Run a slow upkeep step with a time bound (issue #3174).

The split proposal waits on GitHub and on a model, and once ran more than
six minutes. Here a step runs on its own thread and the caller waits at
most ``bound_s``: a step that has not ended by then is left to finish on
its own, and the caller hears that it was cut short.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The longest the loop waits on the split proposal before it moves on.
SPLIT_BOUND_S = 120.0


def run_bounded(step: Callable[[], object], bound_s: float) -> tuple[bool, object]:
    """Run ``step``, waiting at most ``bound_s``; return whether it ended, and its result.

    A raise from a step that ended in time is raised again here.
    """
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dev-org-bounded-step")
    future = pool.submit(step)
    try:
        if not wait([future], timeout=bound_s).done:
            return False, None
        return True, future.result()
    finally:
        pool.shutdown(wait=False)


__all__ = ["SPLIT_BOUND_S", "run_bounded"]
