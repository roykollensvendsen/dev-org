"""Remove an ended delivery's view session at its own end (issue #1302).

Each delivery gets a small tmux view session, ``devorg-t-GH-<n>``. It used to
be removed only by the next reconcile, which runs when another delivery
starts. A loop with a stop request starts none, so on 17 December the view
for #1250 outlived its delivery and the watch waited on it without end.

The delivery entry calls :func:`remove_ended_view` when its run is over,
whatever the loop is doing. The core knows only the two callables it is
given: one that removes a session by name, one that journals a record.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.tmux_sessions import DEVORG_TMUX_SERVER, TmuxSessions

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event a removal that failed writes, naming the session left behind.
SESSION_LEFT = "tmux.session_left"


def real_remover() -> Callable[[str], str | None]:
    """Remove a session on dev-org's own tmux server; the test suite replaces this."""
    return TmuxSessions(server=DEVORG_TMUX_SERVER).remove_ended


def view_name(task_id: str) -> str:
    """The view session's name for one delivery task."""
    return f"devorg-{task_id}"


def remove_ended_view(
    task_id: str,
    *,
    remove: Callable[[str], str | None],
    journal: Callable[[dict[str, object]], None],
) -> str | None:
    """Remove the ended delivery's view; journal ``tmux.session_left`` when it stays.

    ``remove`` takes the session name and returns why it stayed, or ``None``
    when it is gone (or was never there). A raising ``remove`` counts as a
    failure. Returns the reason the session stayed, or ``None``. Never raises:
    a view is best-effort and never fails the delivery.
    """
    name = view_name(task_id)
    try:
        why = remove(name)
    except OSError as error:
        why = str(error) or type(error).__name__
    if why is None:
        return None
    issue = task_id.removeprefix("t-")
    record: dict[str, object] = {
        "event_type": SESSION_LEFT,
        "task_id": task_id,
        "title": issue,
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"issue": issue, "session": name, "why": why},
    }
    journal(record)  # the trace writer is best-effort itself (A28)
    return why
