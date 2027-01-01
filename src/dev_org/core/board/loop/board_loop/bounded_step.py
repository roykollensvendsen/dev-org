"""Run a slow upkeep step with a time bound (issue #3174).

The split proposal waits on GitHub and on a model, and once ran more than
six minutes. Here a step runs on its own thread and the caller waits at
most ``bound_s``: a step that has not ended by then is left to finish on
its own, and the caller hears that it was cut short. While that step is
still running, the next call starts no second copy beside it.

The step runs on a daemon thread (issue #5731). A pool thread is joined when
Python exits, so a cut-short step once kept a stopped loop alive for minutes.

A cut-short step still reports how it ended, through the caller's ``late``
callback on the step's own thread (issue #5986): its outcome used to be lost,
so the journal showed no split ending for days. ``abandon`` tells a stopping
loop whether a step is still running, so the loop can journal that it leaves it.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, wait
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    #: How a cut-short step ended: its result, or its raise.
    Late = Callable[[object, BaseException | None], None]
    #: Waits at most a bound on a step's future; True when the step ended.
    Wait = Callable[[Future[object], float], bool]

#: The longest the loop waits on the split proposal before it moves on.
SPLIT_BOUND_S = 120.0

#: What a bounded run says: the step ended, was cut short, or still ran from before.
ENDED, CUT_SHORT, STILL_RUNNING = "ended", "cut_short", "still_running"


class BoundedStep:
    """One step run with a time bound, never two copies at once."""

    def __init__(self) -> None:
        """Start with no step running."""
        self._running: Future[object] | None = None

    def run(
        self,
        step: Callable[[], object],
        bound_s: float,
        late: Late | None = None,
        wait_for: Wait | None = None,
    ) -> tuple[str, object]:
        """Run ``step``, waiting at most ``bound_s``; return how it went, and its result.

        A raise from a step that ended in time is raised again here. A step cut
        short hands its result or raise to ``late`` once it ends. ``wait_for``
        waits on the step; a test passes one that waits on the loop's clock.
        """
        if self._running is not None and not self._running.done():
            return STILL_RUNNING, None
        future: Future[object] = Future()
        self._running = future
        threading.Thread(target=_fill, args=(future, step), name="dev-org-bounded-step", daemon=True).start()
        if not (wait_for or _wait_done)(future, bound_s):
            if late is not None:
                future.add_done_callback(lambda done: _report_late(done, late))
            return CUT_SHORT, None
        return ENDED, future.result()

    def abandon(self) -> bool:
        """Whether a step is still running, which a stopping loop leaves behind."""
        return self._running is not None and not self._running.done()


def _wait_done(future: Future[object], bound_s: float) -> bool:
    """Wait at most ``bound_s`` for ``future``; True when it ended."""
    return bool(wait([future], timeout=bound_s).done)


def _report_late(future: Future[object], late: Late) -> None:
    """Hand a cut-short step's result, or its raise, to ``late``."""
    error = future.exception()
    late(None if error is not None else future.result(), error)


def split_ended_late(emit: Callable[[str, dict[str, object]], None], clock: Callable[[], float]) -> Late:
    """The ``late`` callback that journals a cut-short split proposal when it ends (issue #5986).

    It writes ``loop.split_proposal`` or ``loop.split_proposal_failed`` as the
    step's own ending would, with ``late`` set and the seconds since its start.
    """
    began = clock()

    def _late(result: object, error: BaseException | None) -> None:
        seconds = round(clock() - began, 3)
        if error is not None:
            emit("loop.split_proposal_failed", {"error": str(error), "late": True, "seconds": seconds})
            return
        emit("loop.split_proposal", {"flags": str(result), "late": True, "seconds": seconds})

    return _late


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


__all__ = ["CUT_SHORT", "ENDED", "SPLIT_BOUND_S", "STILL_RUNNING", "BoundedStep", "split_ended_late"]
