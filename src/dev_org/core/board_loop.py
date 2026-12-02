"""Board loop: periodically pick a clear eligible issue and deliver it.

Implements the loop part of issue #104: dev-org picks work from the board by
itself instead of waiting for someone to run ``deliver --issue N`` by hand.
Selection rules live in ``board.py``; this service owns the rhythm — fetch
the open issues, choose one, deliver it, wait, repeat — and the safety: one
delivery at a time, and never two starts for the same issue.

The board is the durable lease (A05): an issue with an open PR or an
existing branch is not eligible, so a crash or restart that left either one
cannot start a second owner for that issue. The in-process ``_started`` set
is the first line of that guarantee within one loop run; the board's
branch/PR state is the guarantee across runs, because the fetch path marks
owned issues before selection sees them.

The loop knows only callables — ``fetch``, ``select``, ``deliver`` — and
never names an adapter or engine (ADR-DEV-012: the core depends on
contracts, never on concrete adapters). Wiring the real board read and the
delivery runner is the caller's job (the CLI). ``on_event`` carries every
choice and result to the event log, so the loop's work is auditable (A28).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from dev_org.core.board import BoardIssue, select

if TYPE_CHECKING:
    from collections.abc import Callable

#: How long to wait between iterations when the board is fetched again.
DEFAULT_INTERVAL_S = 60


class BoardLoop:
    """Pick one clear eligible issue and deliver it, one at a time.

    ``fetch`` returns the open issues as the selector sees them; ``deliver``
    runs one delivery for a chosen issue; ``select`` picks among the eligible
    candidates (defaults to ``board.select``). ``on_event`` receives a loop
    event as ``(event_type, payload)`` for the audit trail, so every choice
    and result is auditable.
    """

    def __init__(  # noqa: PLR0913 - the loop binds fetch, selection, delivery, sinks, and lease release
        self,
        *,
        fetch: Callable[[], list[BoardIssue]],
        deliver: Callable[[BoardIssue], object],
        select_fn: Callable[[list[BoardIssue]], BoardIssue | None] = select,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
        stop_requested: Callable[[], bool] | None = None,
        release_delivered: Callable[[set[str]], None] | None = None,
    ) -> None:
        """Bind the loop to its fetch, selection, delivery, and event sink.

        ``stop_requested`` is the cross-process half of a graceful stop: a
        callable the loop polls at each cycle boundary (the loop-wide
        ``dev-org interrupt`` stores its request there). The in-process half
        is ``request_stop``, called directly (by a signal handler or a test).
        The loop stops BETWEEN cycles and never cuts a running delivery.

        ``release_delivered`` is an optional reconciliation callback (t-GH-253)
        that releases the durable delivery lease of an issue this loop started,
        once its PR is merged or closed (the issue no longer appears among the
        open issues). Wiring it is the caller's job; the loop only knows the
        contract.
        """
        self.fetch = fetch
        self.deliver = deliver
        self.select_fn = select_fn
        self.on_event = on_event or _no_event
        self.release_delivered = release_delivered
        #: Issues this run has already started; they are never re-picked.
        self._started: set[str] = set()
        self._stop_requested = False
        self._remote_stop = stop_requested if stop_requested is not None else _never_stop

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

    @property
    def requested_stop(self) -> bool:
        """Whether a graceful stop has been requested, in this process or from the loop-wide surface."""
        return self._stop_requested or self._remote_stop()

    def _stopping(self) -> bool:
        """Whether the loop should stop at the next boundary."""
        return self.requested_stop

    def run_once(self) -> BoardIssue | None:
        """One pass: fetch, choose, deliver. Returns the chosen issue or None.

        An issue already started this run is left for the selection to skip,
        so a delivery that left no branch or PR behind is not re-started in a
        tight loop. ``None`` means no clear eligible issue right now; the
        caller decides whether to wait and re-fetch.
        """
        issues = self.fetch()
        self._reconcile_delivered({i.external_id for i in issues})
        candidates = [issue for issue in issues if issue.external_id not in self._started]
        chosen = self.select_fn(candidates)
        if chosen is None:
            self._emit("loop.no_eligible", {"open": [i.external_id for i in candidates]})
            return None
        self._started.add(chosen.external_id)
        self._emit(
            "loop.picked",
            {"external_id": chosen.external_id, "title": chosen.title},
        )
        try:
            result = self.deliver(chosen)
        except Exception as error:  # a failed delivery stays on the board for later
            self._emit("loop.failed", {"external_id": chosen.external_id, "error": str(error)})
            raise
        self._emit("loop.delivered", {"external_id": chosen.external_id, "result": str(result)})
        return chosen

    def run(
        self,
        *,
        max_cycles: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
        interval_s: float = DEFAULT_INTERVAL_S,
    ) -> int:
        """Run the loop and return how many deliveries were started.

        Each cycle fetches the board, chooses one eligible issue, and
        delivers it; between cycles the loop sleeps ``interval_s`` and
        re-fetches, so work that appears later is picked up. ``max_cycles``
        bounds the run for tests and one-shot invocations; ``None`` runs
        until interrupted. ``sleep`` and ``interval_s`` pace the periodic
        re-fetch and are injectable so tests run without real waiting.
        """
        deliveries = 0
        cycles = 0
        while (max_cycles is None or cycles < max_cycles) and not self._stopping():
            cycles += 1
            if self.run_once() is not None:
                deliveries += 1
            # Stop between cycles: the delivery that just ran finished (or was
            # checkpointed by its engine) before the loop stops; the request
            # that arrived while it ran is recorded here as a request, not as
            # a termination of the delivery (issue #225).
            if self._stopping():
                self._emit("loop.stopping", {"deliveries": deliveries, "cycles": cycles})
                break
            # Pace the periodic re-fetch, except after the last bounded cycle.
            if max_cycles is None or cycles < max_cycles:
                sleep(interval_s)
        return deliveries

    def _reconcile_delivered(self, open_ids: set[str]) -> None:
        """Release the lease of an issue this loop started once it is merged/closed.

        A delivered issue's PR is eventually merged or closed, which removes the
        issue from the board's open set. Its delivery lease (acquired at the
        delivery entry, kept on success until the PR leaves review) must then be
        released so the lock never lingers behind a settled issue (t-GH-253, AC
        "released after a merged or closed PR"). The loop only learns of the
        settle by observing the issue vanish from the open fetch; it tells the
        caller through the ``release_delivered`` contract.
        """
        if self.release_delivered is None:
            return
        settled = {identity for identity in self._started if identity not in open_ids}
        if settled:
            self.release_delivered(settled)

    def _emit(self, event_type: str, payload: dict[str, object]) -> None:
        """Send one loop event to the audit sink."""
        self.on_event(event_type, payload)


def _no_event(event_type: str, payload: dict[str, object]) -> None:
    """Discard loop events when the caller supplied no audit sink."""
    del event_type, payload


def _never_stop() -> bool:
    """The default stop_requested: no cross-process stop request is pending."""
    return False


__all__ = ["DEFAULT_INTERVAL_S", "BoardLoop"]
