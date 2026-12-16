"""Back off after failed looks of the board loop, and say when it stays sick (issue #827).

Once a failed look no longer ends the loop (issue #826), a lasting fault
such as GitHub being down or a lost token would make the loop fail every
minute for hours. :class:`CycleBackoff` runs each look through
:func:`~dev_org.core.loop_cycle.guarded_cycle` and counts the failures in a
row: each failure doubles the pause before the next look, up to
:data:`MAX_PAUSE_S`, and the :data:`UNHEALTHY_AFTER`-th failure in a row
writes ``loop.unhealthy`` once. The loop never exits for it; a look that
succeeds resets the count and the pause.

It knows only plain callables, never the loop itself (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.loop_cycle import guarded_cycle

if TYPE_CHECKING:
    from collections.abc import Callable

#: The longest pause between two looks while looks keep failing: 10 minutes.
MAX_PAUSE_S = 10 * 60

#: How many failed looks in a row make the loop report itself unhealthy.
UNHEALTHY_AFTER = 30


class CycleBackoff:
    """Run looks, count the failures in a row, and pace the next look by them."""

    def __init__(
        self,
        interval_s: float,
        emit: Callable[[str, dict[str, object]], None],
        *,
        max_pause_s: float = MAX_PAUSE_S,
        unhealthy_after: int = UNHEALTHY_AFTER,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the normal pause, the event sink, the cap and the unhealthy mark."""
        self._interval_s = interval_s
        self._emit = emit
        self._max_pause_s = max_pause_s
        self._unhealthy_after = unhealthy_after
        self._now = now
        self.in_a_row = 0
        self._since_at: datetime | None = None
        self._failed = False

    def pause(self) -> float:
        """The pause before the next look: doubled per failure in a row, capped.

        The first failure keeps the normal pause; each further one doubles
        it, never past the cap, and never below the normal pause either.
        """
        if self.in_a_row == 0:
            return self._interval_s
        doubled = self._interval_s * float(2 ** min(self.in_a_row - 1, 32))
        return max(self._interval_s, min(doubled, self._max_pause_s))

    def run(self, cycle: Callable[[], int], *, passthrough: tuple[type[BaseException], ...] = ()) -> int:
        """Run one guarded look and account its outcome; return how many deliveries started."""
        self._failed = False
        started = guarded_cycle(cycle, self._record, passthrough=passthrough)
        if not self._failed:
            self.in_a_row = 0
            self._since_at = None
        return started

    def _record(self, kind: str, payload: dict[str, object]) -> None:
        """Count a failed look, name the run and the pause on its event, and warn once."""
        if kind == "loop.cycle_failed":
            self._failed = True
            self.in_a_row += 1
            if self._since_at is None:
                self._since_at = self._now()
            payload = {**payload, "in_a_row": self.in_a_row, "pause_s": int(self.pause())}
        self._emit(kind, payload)
        if self._failed and self.in_a_row == self._unhealthy_after and self._since_at is not None:
            since = self._since_at.isoformat().replace("+00:00", "Z")
            self._emit("loop.unhealthy", {"in_a_row": self.in_a_row, "since_at": since})
