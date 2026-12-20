"""Time a walk of keys in rounds, keeping each key's best time, until every key is fast.

Beside the full suite and other deliveries a key can stay slow for longer than a fixed
number of rounds lasts (issue #1348). As in test_top_key_speed, a still-slow key gets
more rounds, a pause apart, until a budget of seconds runs out.
"""

from __future__ import annotations

import asyncio
import gc
import itertools
import time
from typing import TYPE_CHECKING

from dev_org.tui.tests.test_top_key_speed import LOADED_BUDGET, PAUSE, ROUNDS

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine
    from typing import Any


def _timed(run: Callable[[], Coroutine[Any, Any, list[float]]]) -> list[float]:
    # Late in the whole suite the heap is large, and one garbage collection landing in a
    # timed key costs more than the view's own work: collect first, then hold it off.
    gc.collect()
    gc.disable()
    try:
        return asyncio.run(run())
    finally:
        gc.enable()


def best_key_times(
    run: Callable[[], Coroutine[Any, Any, list[float]]],
    fast: Callable[[list[float]], bool],
) -> list[float]:
    """Each key's best time over the rounds, stopping once ``fast`` accepts them."""
    best: list[float] = []
    deadline = time.monotonic() + LOADED_BUDGET
    for round_ in itertools.count():
        if round_ >= ROUNDS * 2:
            if time.monotonic() > deadline:
                break
            time.sleep(PAUSE)
        took = _timed(run)
        best = [min(a, b) for a, b in zip(best, took, strict=True)] if best else took
        if fast(best):
            break
    return best
