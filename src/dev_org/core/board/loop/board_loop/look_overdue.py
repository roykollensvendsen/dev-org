"""Say where the loop is stuck when it stops looking at the board (issue #3274).

The loop has gone half an hour without a look while lanes stood free, and
the trace could not say where its main thread was. A watchdog thread here
notices a look older than three look intervals with a lane free, writes
``loop.look_overdue`` with the stack of every thread to the trace and to a
file, then starts a fresh look itself and writes whether it ran.
"""

from __future__ import annotations

import faulthandler
import tempfile
import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: How many look intervals may pass with a lane free before the stacks are written.
OVERDUE_LOOKS = 3
#: The shortest look interval the watchdog counts in: a test loop that looks every few
#: milliseconds is never stuck, and a fresh look from here would race its own looks.
MIN_INTERVAL_S = 60.0


def thread_stacks() -> str:
    """Return the stack of every live thread, as :mod:`faulthandler` writes it."""
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as out:
        faulthandler.dump_traceback(out, all_threads=True)
        out.seek(0)
        return out.read()


@dataclass
class LookWatchdog:
    """What the watchdog asks of the loop, and the thread that asks it.

    ``last_look`` gives the clock value of the last look, ``lane_free``
    whether a lane could take work, ``look`` runs a fresh look and returns
    how many deliveries it started. ``dump_path`` is the file in the state
    folder the stacks also go to; ``None`` writes them to the trace only.
    """

    clock: Callable[[], float]
    last_look: Callable[[], float]
    lane_free: Callable[[], bool]
    look: Callable[[], int]
    emit: Callable[[str, dict[str, object]], None]
    interval_s: float
    dump_path: Path | None = None
    _stop: threading.Event = field(default_factory=threading.Event)
    _dumped_for: float | None = None

    def check(self) -> bool:
        """Write the stacks and start a fresh look if a look is overdue; say whether it was."""
        last = self.last_look()
        gap = self.clock() - last
        too_soon = gap < OVERDUE_LOOKS * max(self.interval_s, MIN_INTERVAL_S)
        if too_soon or self._dumped_for == last or not self.lane_free():
            return False
        self._dumped_for = last
        stacks = thread_stacks()
        written = self._write(stacks)
        self.emit("loop.look_overdue", {"gap_s": round(gap, 1), "stacks": stacks, "file": written})
        self._fresh_look()
        return True

    def _write(self, stacks: str) -> str | None:
        if self.dump_path is None:
            return None
        try:
            self.dump_path.parent.mkdir(parents=True, exist_ok=True)
            self.dump_path.write_text(stacks, encoding="utf-8")
        except OSError:
            return None
        return str(self.dump_path)

    def _fresh_look(self) -> None:
        self.emit("loop.look_overdue_retry_started", {})
        started = self.look()  # the loop hands in a guarded look: a failure is written, not raised
        self.emit("loop.look_overdue_retry", {"ran": True, "started": started})

    def start(self, poll_s: float) -> threading.Thread:
        """Check every ``poll_s`` seconds on a daemon thread until :meth:`stop`."""
        thread = threading.Thread(target=self._watch, args=(poll_s,), name="dev-org-look-watch", daemon=True)
        thread.start()
        return thread

    def _watch(self, poll_s: float) -> None:
        while not self._stop.wait(poll_s):
            self.check()

    def stop(self) -> None:
        """End the watch at its next poll."""
        self._stop.set()


__all__ = ["OVERDUE_LOOKS", "LookWatchdog", "thread_stacks"]
