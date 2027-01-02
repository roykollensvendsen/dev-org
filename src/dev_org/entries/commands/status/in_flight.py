"""Whether a running attempt is finishing after the engine's turn (CLI-R20).

An issue counts as running from ``started`` until its pull request opens or
its attempt ends. The engine's turn ends first (``session.ended``); the local
checks and the push come after it and still count as running, even though the
supervisor no longer sees a live engine session. A finish step counts only
while it is recent: a turn that ended long ago with nothing after it is a
dead attempt, not one at its checks (t-GH-607).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_view

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime, timedelta

    from dev_org.foundation.state.models import Event

#: The end of the engine's turn and the steps after it, which keep an attempt
#: in flight. The turn's end counts because ``checks.local`` is written only
#: when the checks are over, so nothing newer stands while they work.
FINISH_STEPS = frozenset({"session.ended", "checks.local", "branch.pushed"})

#: The markers that end the attempt; a finish step counts only when it comes
#: after the newest of them.
CLOSERS = frozenset({"delivery.finished", "loop.delivered", "loop.failed", "attempt.died"})


def finishing(events: Iterable[Event], *, now: datetime, within: timedelta = cli_view.QUIET_AFTER) -> bool:
    """Whether the newest finish step stands after every closer and within ``within`` of ``now``."""
    newest: datetime | None = None
    for event in sorted(events, key=lambda seen: seen.occurred_at):
        if event.event_type in CLOSERS:
            newest = None
        elif event.event_type in FINISH_STEPS:
            newest = event.occurred_at
    return newest is not None and now - newest < within
