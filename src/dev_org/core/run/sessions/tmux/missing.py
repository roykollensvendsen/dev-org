"""Saying once that tmux is missing, and again only after it came back (TMUX-R30).

tmux is never needed (TMUX-R28), so a hub without it runs every delivery as
before. The loop still looks for tmux every few seconds (TMUX-R23), and each
delivery looks again at its end. If each look wrote a line, the log would fill
with repeats and hide the real events (issue #6337). One :class:`MissingTmux`
in the process remembers whether the current absence has been reported: the
first look that finds tmux gone writes one ``tmux.missing`` record, later ones
write nothing, and a look that finds tmux again makes the next absence new.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event a missing tmux writes, once for each time it goes missing.
TMUX_MISSING = "tmux.missing"


class MissingTmux:
    """Whether the absence of tmux seen now has already been written down.

    The loop's tick and the deliveries' lanes (threads) share one process, so
    the flag is held under a lock and one absence is one record for them all.
    """

    def __init__(self) -> None:
        """Start with nothing reported, as a run that has not looked yet."""
        self.reported = False
        self._lock = threading.Lock()

    def look(self, *, present: bool, journal: Callable[[dict[str, object]], None]) -> bool:
        """Note one look at tmux; journal ``tmux.missing`` on a new absence. Returns ``present``."""
        with self._lock:
            new_absence = not present and not self.reported
            self.reported = not present
        if new_absence:
            journal(missing_record())
        return present


def missing_record() -> dict[str, object]:
    """The one trace record that says tmux is missing, shaped like the loop's own events."""
    return {
        "event_type": TMUX_MISSING,
        "task_id": "",
        "title": "",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"why": "tmux is not installed; views are skipped"},
    }


#: The one report of this process, shared by the loop's tick and every delivery's end.
MISSING = MissingTmux()


__all__ = ["MISSING", "TMUX_MISSING", "MissingTmux", "missing_record"]
