"""End an engine's turn at the seconds it was given (issue #5121).

A delivery's budget once reached the engine only as a word in its prompt, so a
hand-back turn ran six minutes past its 976 seconds, into the time meant for
re-running the local checks. The turn is now ended when its seconds are up.
What the engine committed by then is kept, and the delivery reads the cut
turn as one that did not finish: a ``DeliveryPartialError`` carrying the head.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from dev_org.model.contracts.adapter_contracts.engine import DeliveryPartialError

if TYPE_CHECKING:
    from collections.abc import Coroutine

#: The reason a turn ended at its budget gives, after the task's id.
REACHED = "the engine's turn reached its budget of {seconds:.0f}s and was ended"


class TurnLimit:
    """The seconds one engine turn may run; None leaves it unbounded."""

    def __init__(self, seconds: float | None) -> None:
        """Hold the turn's seconds; the clock starts at the first :meth:`bound`."""
        self.seconds = seconds
        self.deadline: float | None = None
        self.reached = False

    def _left(self) -> float | None:
        """The seconds left of the turn, starting its clock on first use."""
        if self.seconds is None:
            return None
        now = time.monotonic()
        if self.deadline is None:
            self.deadline = now + self.seconds
        return max(0.0, self.deadline - now)

    async def bound(self, work: Coroutine[object, object, None]) -> None:
        """Run ``work`` until it ends or the turn's seconds are up; note which."""
        try:
            await asyncio.wait_for(work, timeout=self._left())
        except TimeoutError:
            self.reached = True

    def end_if_reached(self, head: str, task_id: str) -> None:
        """Raise the partial delivery's signal when the turn was ended at its limit."""
        if self.reached and self.seconds is not None:
            raise DeliveryPartialError(head, reason=f"{task_id}: {REACHED.format(seconds=self.seconds)}")
