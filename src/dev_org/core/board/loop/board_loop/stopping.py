"""How the board loop notices that somebody asked it to stop, and remembers who.

The methods here are mixed into :class:`BoardLoop` (issue #3073). A stop is
asked for in this process or from outside it; the loop reads the answer
between cycles, and what it then does with its lanes is in ``lanes.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable


class StopRequests:
    """The board loop's stop requests, mixed into :class:`BoardLoop`.

    The fields below are set by :class:`BoardLoop`; they are named here so
    the methods know their types.
    """

    _stop_requested: bool
    _remote_stop: Callable[[], str | None]
    _remote_author: str | None

    def request_stop(self) -> None:
        """Ask the loop to stop at the next cycle boundary (graceful stop).

        A delivery already running is allowed to finish; the loop stops before
        it would start another (issue #225). A received interrupt request is
        reported as a request, not as a confirmed termination, until the loop
        records the stop. This is the in-process surface (a signal handler or
        a test calls it); the loop-wide ``dev-org interrupt`` arrives through
        the ``stop_requested`` callable.
        """
        self._stop_requested = True

    def _refresh_remote_author(self) -> None:
        """Read the loop-wide stop request once and remember its author.

        The cross-process surface (the shared ``loop-stop`` marker) names who
        asked the loop to stop, so ``loop.stopping`` can say the author
        (t-GH-828). When no request is pending the callable returns None and
        the author is re-read on the next poll, so a request that lands mid-run
        is still picked up; once a request names an author the author is kept
        so two reads of the request cannot disagree.
        """
        if self._remote_author is not None:
            return
        author = self._remote_stop()
        if author is not None:
            self._remote_author = author

    @property
    def requested_stop(self) -> bool:
        """Whether a graceful stop has been requested, in this process or from the loop-wide surface."""
        self._refresh_remote_author()
        return self._stop_requested or self._remote_author is not None

    def _stopping(self) -> bool:
        """Whether the loop should stop at the next boundary."""
        return self.requested_stop

    def _stop_source(self) -> str:
        """Who asked the loop to stop: a signal or caller here, or the marker's author.

        The cross-process request names its author (t-GH-828) — such as
        ``"dev-org stop"`` — so the stopping event says who, instead of only
        that the marker held. A marker that names no author (an empty or legacy
        one) is reported as ``author unknown``, so a stop no one can explain
        still stops the loop as before.
        """
        self._refresh_remote_author()
        if self._stop_requested:
            return "this process"
        return self._remote_author or "author unknown"
