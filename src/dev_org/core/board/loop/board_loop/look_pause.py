"""Pauses the loop while its looks at the board keep failing (DEL-R47, issue #5677).

A look that fails starts nothing, and the loop goes on to the next one. This
file says so once: ``loop.paused`` with the fault's words at the first failed
look, and ``loop.resumed`` after the first look that goes through. The reason
is ``look_failed``, unless the fault itself says that GitHub could not be read.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.policy import failure_reason
from dev_org.model.contracts.delivery_error import GITHUB_UNREACHABLE

if TYPE_CHECKING:
    from collections.abc import Callable

    type Emit = Callable[[str, dict[str, object]], None]

#: The ``loop.paused`` reason of a failed look that no other reason names.
LOOK_FAILED = "look_failed"


class LookPause:
    """Hears how each look went, and writes each pause and resume once."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """The loop starts out not paused."""
        self._clock = clock
        self._reason: str | None = None
        self._paused_at = 0.0

    def failed(self, error: Exception, emit: Emit) -> None:
        """Pause on a failed look; one more for the same reason writes nothing."""
        reason = GITHUB_UNREACHABLE if failure_reason(error) == GITHUB_UNREACHABLE else LOOK_FAILED
        if reason == self._reason:
            return
        if self._reason is None:
            self._paused_at = self._clock()
        self._reason = reason
        emit("loop.paused", {"reason": reason, "error": str(error) or repr(error), "resumes": None})

    def went_through(self, emit: Emit) -> None:
        """Write the end of an open pause; nothing when none is open."""
        if self._reason is None:
            return
        reason, self._reason = self._reason, None
        paused_s = int(self._clock() - self._paused_at)
        emit("loop.resumed", {"paused_s": paused_s, "by": "look_went_through", "reason": reason})


__all__ = ["LOOK_FAILED", "LookPause"]
