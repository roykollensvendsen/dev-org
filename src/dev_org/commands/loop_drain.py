"""What a loop asked to stop does as it starts draining (t-GH-1098, t-GH-1297).

A loop told to stop picks no new work: it names the issues it still finishes,
so a fresh loop on the new code fills the free lanes without taking one of
them, and it writes ``loop.draining`` on the trace with those issues.

The stop request is taken exactly once, when draining begins. A draining loop
used to remove the shared stop request again as it exited; by then that
request could be a newer one meant for the fresh loop beside it, which then
never saw its stop and kept picking on old code (17 Dec).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org.core import restart_handoff

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board import BoardIssue

#: The trace event a loop writes when it stops picking and starts draining.
DRAINING_EVENT = "loop.draining"


class DrainHandOff:
    """The loop's ``on_draining`` hook: announce the running issues, take the stop once."""

    def __init__(
        self,
        emit: Callable[[str, dict[str, object]], None],
        consume_stop: Callable[[], None],
        announce: Callable[..., None] = restart_handoff.announce,
    ) -> None:
        """Bind the trace, the stop request's removal and the hand-off file."""
        self._emit, self._consume_stop, self._announce = emit, consume_stop, announce
        #: True once this loop has begun draining and taken its stop request.
        self.handed_off = False

    def __call__(self, issues: list[BoardIssue], lanes: Sequence[str] = ()) -> None:
        """Name the running issues and lanes; the first call also takes the stop and writes the event."""
        running = [issue.external_id for issue in issues]
        self._announce(running, lanes=list(lanes))
        if self.handed_off:
            return  # the end of draining: the entry above is cleared, nothing else
        self.handed_off = True
        self._consume_stop()
        self._emit(DRAINING_EVENT, {"pid": os.getpid(), "issues": running})


__all__ = ["DRAINING_EVENT", "DrainHandOff"]
