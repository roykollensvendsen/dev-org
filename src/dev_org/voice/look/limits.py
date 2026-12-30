"""How long a look tool may wait for its sources (VOICE-R29).

Every tool answers within its limit, and gives up on a source one second
before it. A source read that is still running when its time is up is
left behind in its own thread and counts as lost; the answer is shaped
from the sources that did answer. Only ``devorg_status`` has a limit so
far; the other tools follow in their own slice.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

#: The limit of each tool's whole answer, in seconds (VOICE-R29).
TOOL_LIMITS: dict[str, float] = {"devorg_status": 4.0}
#: How long before the tool's own limit a source read is given up.
SOURCE_MARGIN = 1.0


def source_limit(tool: str) -> float | None:
    """The seconds a source read may take for this tool, or None for no limit."""
    limit = TOOL_LIMITS.get(tool)
    return None if limit is None else limit - SOURCE_MARGIN


class _Read(threading.Thread):
    """One source read in its own thread, keeping its value or its error."""

    def __init__(self, read: Callable[[], Any]) -> None:
        """Hold the read to run; nothing runs until the thread starts."""
        super().__init__(daemon=True)
        self._read = read
        self.value: Any = None
        self.done = False
        self.error: OSError | ValueError | None = None

    def run(self) -> None:
        """Read once, keeping the value or a read's error for the caller."""
        try:
            self.value = self._read()
        except (OSError, ValueError) as error:
            self.error = error
        self.done = True


def read_within(reads: dict[str, Callable[[], Any]], seconds: float) -> tuple[dict[str, Any], set[str]]:
    """Run every read at once; the values that came in time, and the names that did not.

    The reads share one deadline, so two slow sources cost the limit
    once, never twice. A file or format error a read raised in time is
    raised here, as it was before the limit; a read that ended any
    other way gave no value, so it counts as late too.
    """
    deadline = time.monotonic() + seconds
    threads = {name: _Read(read) for name, read in reads.items()}
    for thread in threads.values():
        thread.start()
    values: dict[str, Any] = {}
    late: set[str] = set()
    for name, thread in threads.items():
        thread.join(max(0.0, deadline - time.monotonic()))
        if not thread.done:
            late.add(name)
        elif thread.error is not None:
            raise thread.error
        else:
            values[name] = thread.value
    return values, late
