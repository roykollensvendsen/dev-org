"""Remove an ended delivery's view session at its own end (issue #1302).

Each delivery gets a small tmux view session, ``devorg-t-GH-<n>``. It used to
be removed only by the next reconcile, which runs when another delivery
starts. A loop with a stop request starts none, so on 17 December the view
for #1250 outlived its delivery and the watch waited on it without end.

The delivery entry calls :func:`remove_ended_view` when its run is over,
whatever the loop is doing. The core knows only the two callables it is
given: one that removes a session by name, one that journals a record.

A hub without tmux has no view to remove (TMUX-R28). The entry passes
``present``, and a missing tmux then writes one ``tmux.missing`` record for
the whole run, never one per delivery (TMUX-R30, issue #6247).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.tmux import DEVORG_TMUX_SERVER, TmuxSessions, tmux_available

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event a removal that failed writes, naming the session left behind.
SESSION_LEFT = "tmux.session_left"

#: The event a run writes once when tmux is not installed (TMUX-R30).
TMUX_MISSING = "tmux.missing"


class MissingReport:
    """Whether this run has already said that tmux is missing.

    The loop runs its deliveries in one process, side by side on lanes
    (threads), so one flag in the process, held under a lock, is one report
    for the whole run.
    """

    def __init__(self) -> None:
        """Start a run that has reported nothing yet."""
        self.reported = False
        self._lock = threading.Lock()

    def once(self, journal: Callable[[dict[str, object]], None]) -> None:
        """Journal ``tmux.missing`` the first time only; later calls write nothing."""
        with self._lock:
            if self.reported:
                return
            self.reported = True
        journal(_record(TMUX_MISSING, "", {"why": "tmux is not installed; views are skipped"}))


#: The one report of this process; a test replaces it with a fresh one.
MISSING = MissingReport()


def real_remover() -> Callable[[str], str | None]:
    """Remove a session on dev-org's own tmux server; the test suite replaces this."""
    return TmuxSessions(server=DEVORG_TMUX_SERVER).remove_ended


def real_present() -> Callable[[], bool]:
    """Whether a usable tmux is installed: on the path and 3.2 or newer (TMUX-R28)."""
    return tmux_available


def view_name(task_id: str) -> str:
    """The view session's name for one delivery task."""
    return f"devorg-{task_id}"


def remove_ended_view(
    task_id: str,
    *,
    remove: Callable[[str], str | None],
    journal: Callable[[dict[str, object]], None],
    present: Callable[[], bool] | None = None,
) -> str | None:
    """Remove the ended delivery's view; journal ``tmux.session_left`` when it stays.

    ``remove`` takes the session name and returns why it stayed, or ``None``
    when it is gone (or was never there). A raising ``remove`` counts as a
    failure. Returns the reason the session stayed, or ``None``. Never raises:
    a view is best-effort and never fails the delivery. When ``present`` says
    tmux is not installed, nothing is removed and the run reports it once.
    """
    if present is not None and not present():
        MISSING.once(journal)
        return None
    name = view_name(task_id)
    try:
        why = remove(name)
    except OSError as error:
        why = str(error) or type(error).__name__
    if why is None:
        return None
    issue = task_id.removeprefix("t-")
    record = _record(SESSION_LEFT, task_id, {"issue": issue, "session": name, "why": why})
    journal(record)  # the trace writer is best-effort itself (A28)
    return why


def _record(event_type: str, task_id: str, payload: dict[str, object]) -> dict[str, object]:
    """One trace record shaped like the loop's own events."""
    return {
        "event_type": event_type,
        "task_id": task_id,
        "title": task_id.removeprefix("t-"),
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
