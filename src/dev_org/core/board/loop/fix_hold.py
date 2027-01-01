"""The hold for fixes the loop still stands on, read from the end of its trace (issue #6675).

While three or more of its own pull requests wait for a retry, the loop starts
no new issue and writes ``loop.held_for_fixes`` with their numbers. The hold
ends with ``loop.fixes_cleared``, or with a stop or a new start. Like a pause
(:mod:`dev_org.core.board.loop.loop_pause`), only the trace's end is read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.board.loop.loop_pause import moment, newest_first

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path

HELD_EVENT = "loop.held_for_fixes"
CLEARED_EVENT = "loop.fixes_cleared"

#: The events that settle whether a hold for fixes stands.
_DECIDING = (HELD_EVENT, CLEARED_EVENT, "loop.stopping", "loop.started")


@dataclass(frozen=True)
class StandingFixHold:
    """A hold for fixes nothing has ended: since when, and which pull requests it waits on."""

    since: datetime | None
    prs: tuple[str, ...]
    issues: tuple[str, ...]

    def words(self) -> str:
        """The hold in one line, as ``dev-org status`` shows it."""
        names = [f"PR #{pr}" for pr in self.prs] or [f"issue #{issue}" for issue in self.issues]
        return f"new issues held until these are fixed: {', '.join(names)}"


def standing_fix_hold(trace: Path, loop_started: datetime | None = None) -> StandingFixHold | None:
    """The hold for fixes the loop stands on, or None when the newest one has ended.

    A hold from before ``loop_started``, when the running loop took over, is over.
    """
    try:
        newest = next(newest_first(trace, _DECIDING), None)
    except OSError:
        return None
    if newest is None or newest["event_type"] != HELD_EVENT:
        return None
    since = moment(newest.get("occurred_at"))
    if since is not None and loop_started is not None and since < loop_started:
        return None
    payload = newest.get("payload")
    facts = payload if isinstance(payload, dict) else {}
    return StandingFixHold(since=since, prs=_names(facts.get("prs")), issues=_names(facts.get("issues")))


def _names(value: object) -> tuple[str, ...]:
    """The numbers a payload list names, as text; nothing when it is not a list."""
    return tuple(str(item) for item in value) if isinstance(value, list) else ()


__all__ = ["CLEARED_EVENT", "HELD_EVENT", "StandingFixHold", "standing_fix_hold"]
