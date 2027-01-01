"""Where a running attempt stands between the engine's turn and its pull request (CLI-R20).

An issue counts as running from ``started`` until its pull request opens or
its attempt ends. The engine's turn ends first (``session.ended``); the local
checks and the push come after it and still count as running. The pull
request opening takes the issue out of RUNNING even before the store marks
the attempt completed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.foundation.state.models import Event

#: The end of the engine's turn and the steps after it, which keep an attempt
#: in flight. The turn's end counts because ``checks.local`` is written only
#: when the checks are over, so nothing newer stands while they work.
FINISH_STEPS = frozenset({"session.ended", "checks.local", "branch.pushed"})

#: The markers that end the attempt; a finish step counts only when it comes
#: after the newest of them.
CLOSERS = frozenset({"delivery.finished", "loop.delivered", "loop.failed", "attempt.died"})

#: What one attempt's events say: its pull request opened, it is finishing
#: after the engine's turn, or nothing beyond the supervisor's own reading.
Stage = Literal["opened", "finishing", "unsaid"]


def stage(events: Iterable[Event]) -> Stage:
    """The attempt's stage read from its events, in the order they happened."""
    finishing = False
    for event in sorted(events, key=lambda seen: seen.occurred_at):
        kind = event.event_type
        if kind == "pr.opened":
            return "opened"
        if kind in CLOSERS:
            finishing = False
        elif kind in FINISH_STEPS:
            finishing = True
    return "finishing" if finishing else "unsaid"
