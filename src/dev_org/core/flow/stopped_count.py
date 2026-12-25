"""Count the issues that stopped after their attempts, and raise a lesson when they pile up (issue #4109).

A ``stopped`` issue belongs to dev-org's groomer. When their number grows
for two hours in a row the groomer is not keeping up, so the watch writes
one ``flow.stopped_growing`` with a lesson's title and body. Every cycle
it writes ``flow.stopped_count`` with the count, so the trace names it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.labels import STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.board import BoardIssue

COUNTED = "flow.stopped_count"
GROWING = "flow.stopped_growing"
#: The span the count must grow over, hour after hour.
HOUR = timedelta(hours=1)


class StoppedCountWatch:
    """Once per cycle: count the ``stopped`` issues; one lesson per growing spell."""

    def __init__(
        self,
        issues: Callable[[], Sequence[BoardIssue]],
        emit: Callable[[str, dict[str, object]], None],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the watch to the board's open issues, the event sink and the clock."""
        self._issues = issues
        self._emit = emit
        self._now = now
        self._samples: list[tuple[datetime, int]] = []
        self._raised = False

    def _count_at(self, moment: datetime) -> int | None:
        """The newest count taken at or before ``moment``, or None before the first."""
        older = [count for at, count in self._samples if at <= moment]
        return older[-1] if older else None

    def growing(self, now: datetime, count: int) -> bool:
        """Whether the count grew in each of the last two hours."""
        hour_ago = self._count_at(now - HOUR)
        two_ago = self._count_at(now - 2 * HOUR)
        if hour_ago is None or two_ago is None:
            return False
        return count > hour_ago > two_ago

    def step(self) -> int:
        """Count this cycle, and raise the lesson once while the count keeps growing."""
        now = self._now()
        count = sum(1 for issue in self._issues() if STOPPED_LABEL in issue.labels)
        self._emit(COUNTED, {"stopped": count})
        grew = self.growing(now, count)
        self._samples.append((now, count))
        self._samples = [(at, n) for at, n in self._samples if at >= now - 3 * HOUR]
        if grew and not self._raised:
            self._emit(GROWING, _lesson(count))
        self._raised = grew
        return count


def _lesson(count: int) -> dict[str, object]:
    """The lesson the growth raises: its title and body."""
    return {
        "stopped": count,
        "title": f"Stopped issues grew for two hours, to {count}",
        "body": (
            f"{count} open issues carry `{STOPPED_LABEL}`, and the number grew in each of the last "
            "two hours. The groomer is not taking them back as fast as attempts stop: find why."
        ),
    }


__all__ = ["COUNTED", "GROWING", "StoppedCountWatch"]
