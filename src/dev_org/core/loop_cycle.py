"""The pacing parts of one board-loop cycle (t-GH-1070).

A cycle used to start at most one delivery and ran the slow split proposal
every time, so a loop allowed four lanes kept only two busy (15 Dec). This
module holds the pieces that fix that, apart from the large loop file:

- :func:`fill_free_lanes` starts a delivery on every free lane the board
  has an eligible, non-overlapping issue for, in the same cycle.
- :class:`SplitCadence` lets the split proposal run at most once every
  :data:`SPLIT_PROPOSAL_INTERVAL_S` seconds; the cycles between skip it.

Both know only plain callables, never the loop itself, so the module graph
keeps one direction (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The shortest gap between two split proposals: 30 minutes (t-GH-1070 AC2).
SPLIT_PROPOSAL_INTERVAL_S = 30 * 60


class SplitCadence:
    """Whether the split proposal is due this cycle, at most once per interval.

    The first ask is always due; after a due answer every ask within
    ``interval_s`` seconds of it is not, so the slow board scan stays off the
    path that starts deliveries.
    """

    def __init__(self, clock: Callable[[], float], interval_s: float = SPLIT_PROPOSAL_INTERVAL_S) -> None:
        """Bind the cadence to the loop's clock and the shortest gap between runs."""
        self._clock = clock
        self._interval_s = interval_s
        self._last_run: float | None = None

    def due(self) -> bool:
        """True when the proposal should run now; records the run when it is."""
        now = self._clock()
        if self._last_run is not None and now - self._last_run < self._interval_s:
            return False
        self._last_run = now
        return True


def fill_free_lanes[Issue](
    first: Issue,
    *,
    free_lanes: int,
    has_free_lane: Callable[[], bool],
    start: Callable[[Issue], None],
    next_pick: Callable[[], Issue | None],
) -> int:
    """Start ``first`` and then one more delivery per free lane; return the count.

    ``next_pick`` chooses again from the same look of the board, after the
    started issues joined the running account, so an issue whose files
    overlap a lane just started is left for a later cycle. At most
    ``free_lanes`` start, the lanes free when the cycle began, so a delivery
    that fails at once cannot spin through the board within one cycle. The
    filling also stops when ``has_free_lane`` says no or no issue is left.
    """
    start(first)
    started = 1
    while started < free_lanes and has_free_lane():
        chosen = next_pick()
        if chosen is None:
            break
        start(chosen)
        started += 1
    return started


def sleep_with_tick(
    sleep: Callable[[float], None],
    total: float,
    tick_interval: float,
    tick: Callable[[], None] | None,
) -> None:
    """Sleep ``total`` seconds, running the ordering tick on its own cadence.

    ``TMUX-R23``/``TMUX-R22`` — the one session stays in order at least
    every 5 seconds even while the loop sleeps up to 60 seconds between board
    looks. ``tick`` runs at ``tick_interval`` marks through the sleep and must
    swallow its own failures (TMUX-R28). With no tick, or a non-positive
    ``tick_interval`` (``--interval 0``), this is a plain sleep, so a bounded
    one-shot run never busy-waits.
    """
    if tick is None or tick_interval <= 0:
        sleep(total)
        return
    remaining = total
    while remaining > 0:
        tick()
        step = min(tick_interval, remaining)
        sleep(step)
        remaining -= step
