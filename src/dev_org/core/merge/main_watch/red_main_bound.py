"""How far the lanes keep working while main is red (issue #4492).

A red main from a known failing test no longer stops every lane: a delivery
that fails only main's test waits for main instead of failing (issue #4491).
Two bounds still hold new work: as many pull requests waiting for main as
there are lanes, and a main red for longer than two hours. A red main whose
failing tests are not known holds new work as before.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.model.results.red_runs import WAITS_FOR_MAIN

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.model.results.main_runs import MainRun

#: How long main may stay red before the loop starts no new work.
RED_LIMIT = dt.timedelta(hours=2)

#: The bound that held new work, as the trace names it.
UNKNOWN = "unknown_test"
LANES_FULL = "lanes_full"
RED_TOO_LONG = "red_too_long"


@dataclass(frozen=True)
class LaneRoom:
    """The loop's lanes, and how to count the pull requests that wait for main."""

    lanes: int
    waiting: Callable[[], int]

    def bound(self, red: Sequence[MainRun], now: dt.datetime) -> str | None:
        """The bound that holds new work now, or None when the lanes keep working."""
        if not red or not known_failing(red[-1]):
            return UNKNOWN
        return holding_bound(red, now, waiting=self.waiting(), lanes=self.lanes)


def waiting_for_main(prs: Iterable[Mapping[str, object]]) -> int:
    """How many open pull requests say they wait for main (issue #4491's note)."""
    return sum(1 for pr in prs if WAITS_FOR_MAIN in str(pr.get("body") or ""))


def known_failing(run: MainRun) -> bool:
    """Whether a red run names the tests it failed, not only its job."""
    return any("::" in test for test in run.failing_tests)


def holding_bound(red: Sequence[MainRun], now: dt.datetime, *, waiting: int, lanes: int) -> str | None:
    """The bound that holds new work on a main red from a known test, or None for none."""
    if now - red[0].made > RED_LIMIT:
        return RED_TOO_LONG
    if waiting >= lanes:
        return LANES_FULL
    return None
