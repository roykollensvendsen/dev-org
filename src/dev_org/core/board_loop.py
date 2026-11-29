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

    def __init__(
        self,
        *,
        fetch: Callable[[], list[BoardIssue]],
        deliver: Callable[[BoardIssue], object],
        select_fn: Callable[[list[BoardIssue]], BoardIssue | None] = select,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
    ) -> None:
        """Bind the loop to its fetch, selection, delivery, and event sink."""
        self.fetch = fetch
        self.deliver = deliver
        self.select_fn = select_fn
        self.on_event = on_event or _no_event
        #: Issues this run has already started; they are never re-picked.
        self._started: set[str] = set()

    def run_once(self) -> BoardIssue | None:
        """One pass: fetch, choose, deliver. Returns the chosen issue or None.

        An issue already started this run is left for the selection to skip,
        so a delivery that left no branch or PR behind is not re-started in a
        tight loop. ``None`` means no clear eligible issue right now; the
        caller decides whether to wait and re-fetch.
        """
        issues = self.fetch()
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
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            if self.run_once() is not None:
                deliveries += 1
            # Pace the periodic re-fetch, except after the last bounded cycle.
            if max_cycles is None or cycles < max_cycles:
                sleep(interval_s)
        return deliveries

    def _emit(self, event_type: str, payload: dict[str, object]) -> None:
        """Send one loop event to the audit sink."""
        self.on_event(event_type, payload)


def _no_event(event_type: str, payload: dict[str, object]) -> None:
    """Discard loop events when the caller supplied no audit sink."""
    del event_type, payload


__all__ = ["DEFAULT_INTERVAL_S", "BoardLoop"]
