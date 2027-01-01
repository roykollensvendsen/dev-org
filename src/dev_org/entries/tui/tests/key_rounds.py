"""Timing a walk of keys on a busy machine: the best of several rounds per key.

Beside the full parallel suite one round can be slow for reasons that are not
the view's own work, and the neighbours' load can outlast a quick run of
rounds. A key counts as slow only if it stays slow in every round: after the
quick rounds, a still-slow key gets more rounds, a pause apart, until the
budget of ``test_top_key_speed`` runs out (issue #2235).
"""

from __future__ import annotations

import asyncio
import gc
import itertools
import time
from collections.abc import Callable, Collection, Coroutine
from typing import Any

from dev_org.entries.tui.tests.test_top_key_speed import LOADED_BUDGET, PAUSE, ROUNDS

Walk = Callable[[], Coroutine[Any, Any, list[float]]]


def best_of_rounds(walk: Walk, limit: float, skip: Collection[int] = ()) -> list[float]:
    """The least processor time each key took over the rounds the walk needed.

    ``skip`` holds the places of keys whose time is not judged, so they never
    hold the rounds going.
    """
    best: list[float] = []
    deadline = time.monotonic() + LOADED_BUDGET
    for round_ in itertools.count():
        if round_ >= ROUNDS * 2:
            if time.monotonic() > deadline:
                break
            time.sleep(PAUSE)
        best = _merge(best, _one_round(walk))
        if _all_fast(best, limit, skip):
            break
    return best


def _one_round(walk: Walk) -> list[float]:
    # Late in the whole suite the heap is large, and one garbage collection landing in a
    # timed key costs more than the view's own work: collect first, then hold it off.
    gc.collect()
    gc.disable()
    try:
        return asyncio.run(walk())
    finally:
        gc.enable()


def _merge(best: list[float], took: list[float]) -> list[float]:
    if not best:
        return took
    return [min(a, b) for a, b in zip(best, took, strict=True)]


def _all_fast(best: list[float], limit: float, skip: Collection[int]) -> bool:
    return all(t < limit for i, t in enumerate(best) if i not in skip)
