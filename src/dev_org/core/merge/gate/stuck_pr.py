"""Hand a red or conflicted pull request that no delivery works on back to one (issue #6280).

On 31 December PR #6236 (issue #6227) failed its checks at 05.13 UTC, then
conflicted with main, and no delivery was working on it. The loop skipped
issue #6227 on every pass with "it already has an open PR" for over an hour,
until the supervisor closed the PR by hand. The loop mended such a pull
request only at the open pull request limit (issue #4732); below the limit
nothing ever sent it back.

This module holds the one decision the loop needs below the limit: whether a
stuck pull request is due for a hand-back now, and the journal line each
hand-back writes. A pull request goes back at most :data:`MAX_HANDBACKS`
times in a run, each at least one delivery's time limit after the last, so
a mend that cannot fix it never takes a lane on every look.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.model.results.sent_back import DELIVERY_LIMIT

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event each hand-back of a stuck pull request writes to the journal.
HANDBACK_EVENT = "loop.stuck_pr_handback"
#: How many times one pull request is handed back in a run before it is left to a person.
MAX_HANDBACKS = 3


@dataclass
class StuckHandbacks:
    """When each stuck pull request was handed back this run, on ``clock``."""

    clock: Callable[[], float] = time.monotonic
    #: The seconds a hand-back waits after the last one for the same pull request.
    wait: float = DELIVERY_LIMIT.total_seconds()
    given: dict[str, list[float]] = field(default_factory=dict)

    def due(self, pr: str) -> bool:
        """Whether the pull request may go back to a delivery now."""
        times = self.given.get(pr, [])
        if len(times) >= MAX_HANDBACKS:
            return False
        return not times or self.clock() - times[-1] >= self.wait

    def record(
        self, *, issue: str, pr: str, why: str, emit: Callable[[str, dict[str, object]], None]
    ) -> None:
        """Note the hand-back and journal it with the pull request, the issue and the reason."""
        times = self.given.setdefault(pr, [])
        times.append(self.clock())
        emit(HANDBACK_EVENT, {"external_id": issue, "pr": pr, "reason": why, "handback": len(times)})


__all__ = ["HANDBACK_EVENT", "MAX_HANDBACKS", "StuckHandbacks"]
