"""The merge pass on its own timer, apart from the loop's cycles (issue #1572).

The merge pass arms or merges green pull requests. Run between the loop's
cycles, it ran less often when every lane was busy: a median gap near seven
minutes and a longest of thirty. Here it runs on its own clock, at most
``every_s`` apart whether lanes are busy or not, and never two at once.

The step is anonymous: the caller wires the merge pass, so the core knows the
contract only (ADR-DEV-012). Its events are the loop's own ``loop.merge`` and
``loop.merge_failed``, so the Stats tab reads them unchanged. Each pass also
writes ``merge.pass_timed``: its start, its length, the open pull requests and
the seconds per step kind, with any step over a minute named (issue #4404).
"""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.merge.gate import merge_pass_clock
from dev_org.foundation.support import memory_jump

if TYPE_CHECKING:
    from collections.abc import Callable

#: The longest gap between two merge passes (issue #1572, AC1).
MERGE_EVERY_S = 120.0
#: How often the timer thread looks whether a pass is due.
POLL_S = 5.0


class MergeTimer:
    """Run a merge step at most ``every_s`` apart, one at a time, best-effort."""

    def __init__(
        self,
        step: Callable[[], object],
        emit: Callable[[str, dict[str, object]], None],
        *,
        every_s: float = MERGE_EVERY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Wire the caller's merge step and the sink its events go to."""
        self.step = step
        self.emit = emit
        self.every_s = every_s
        self.clock = clock
        self._last: float | None = None
        self._running = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def due(self) -> bool:
        """True when no pass ran yet or the last one started ``every_s`` ago."""
        return self._last is None or self.clock() - self._last >= self.every_s

    def run_if_due(self) -> bool:
        """Run one pass when it is due and none runs; say whether it ran."""
        if not self._running.acquire(blocking=False):
            return False
        try:
            if not self.due():
                return False
            self._last = self.clock()
            self._timed_pass()
            return True
        finally:
            self._running.release()

    def _timed_pass(self) -> None:
        """Run one pass with a pass clock open, then record how long it took and where."""
        started_at = datetime.now(UTC).isoformat()
        pass_clock = merge_pass_clock.PassClock(clock=self.clock)
        start, memory = self.clock(), memory_jump.rss_mb()
        token = merge_pass_clock.opened(pass_clock)
        try:
            self._one_pass()
        finally:
            merge_pass_clock.closed(token)
            record = timed_record(pass_clock, started_at, self.clock() - start)
            # The process's memory before and after, and a jump named (issue #6812).
            self.emit("merge.pass_timed", record | memory_jump.after_step("merge_pass", memory, self.emit))

    def _one_pass(self) -> None:
        """Run the step once and journal what it did or why it failed."""
        try:
            result = self.step()
        except Exception as error:  # noqa: BLE001 - a failed pass must not stop the timer
            self.emit("loop.merge_failed", {"error": str(error)})
        else:
            self.emit("loop.merge", {"pass": str(result)})

    def run(self, wait: Callable[[float], object], *, poll_s: float = POLL_S) -> None:
        """Look for a due pass every ``poll_s`` until stopped; ``wait`` paces the looks."""
        while not self._stop.is_set():
            self.run_if_due()
            wait(poll_s)

    def start(self, *, poll_s: float = POLL_S) -> None:
        """Run the timer on its own daemon thread, woken early by :meth:`stop`."""
        self._thread = threading.Thread(
            target=self.run,
            args=(self._stop.wait,),
            kwargs={"poll_s": poll_s},
            name="dev-org-merge-timer",
            daemon=True,
        )
        self._thread.start()

    def stop(self, *, join_s: float = 30.0) -> None:
        """Stop the timer; a pass already running finishes first."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(join_s)


def timed_record(
    pass_clock: merge_pass_clock.PassClock, started_at: str, seconds: float
) -> dict[str, object]:
    """The ``merge.pass_timed`` payload: when the pass began, how long it took, and where the time went."""
    return {
        "started_at": started_at,
        "seconds": round(seconds, 3),
        "open_prs": pass_clock.open_prs,
        "steps": dict(pass_clock.seconds),
        "slow_steps": list(pass_clock.slow),
    }
