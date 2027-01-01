"""A red-main mend's draft turns ready as soon as CI is green (issue #4656).

On 26.12 the main watch filed issue #4650 for a red main and PR #4653 mended
it in ten minutes, but the draft sat green for half an hour. A draft turns
ready on a green CI only when every criterion has a named test in the
engine's report, and the watch's issue names its tests in its criteria
instead. This module reads those tests from the criteria, so the ready-on-CI
round (:mod:`dev_org.core.merge.drafts.ready_on_ci_round`) can wait on CI for the draft,
and names a mend's draft that still sits green after :data:`STUCK_AFTER`.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: How long a mend's draft may sit with a green CI before it is reported stuck.
STUCK_AFTER = dt.timedelta(minutes=10)

#: The event a mend's draft writes when it stays a draft that long.
STUCK_EVENT = "main.mend_stuck"

#: A red-main criterion: "`path::name` passes." from the watch, or "... passes on main." from the mend.
_MENDED = re.compile(r"`([^`]+::[^`]+)` passes(?: on main)?\.?$")


def mended_test(criterion: str) -> str | None:
    """The test a red-main issue's criterion asks to pass again, or None for any other criterion."""
    found = _MENDED.search(criterion.strip())
    return found.group(1) if found else None


def mended_tests(criteria: Sequence[str]) -> tuple[str, ...]:
    """The tests a red-main issue mends, read from its criteria; empty for any other issue."""
    return tuple(test for test in map(mended_test, criteria) if test)


class StuckMends:
    """Name a mend's draft that stays a draft with a green CI for :data:`STUCK_AFTER`."""

    def __init__(self, now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC)) -> None:
        """Hold the clock; the first green look at each pull request starts its wait."""
        self.now = now
        self._green_since: dict[str, dt.datetime] = {}
        self._told: set[str] = set()

    def green(
        self, pr: str, tests: Sequence[str], on_event: Callable[[str, dict[str, object]], None]
    ) -> None:
        """A look saw draft ``pr`` green but still a draft: write the event once it has waited too long."""
        since = self._green_since.setdefault(pr, self.now())
        waited = self.now() - since
        if waited <= STUCK_AFTER or pr in self._told:
            return
        self._told.add(pr)
        on_event(STUCK_EVENT, {"pr": pr, "mends": list(tests), "minutes": int(waited.total_seconds() // 60)})

    def forget(self, pr: str) -> None:
        """Draft ``pr`` turned ready or left: its wait is over."""
        self._green_since.pop(pr, None)
        self._told.discard(pr)
