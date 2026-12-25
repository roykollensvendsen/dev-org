"""Start one fix-forward delivery when main stays red (issue #4176).

On 25.12 main stayed red for twenty minutes: the watch held every lane but
started nothing to mend it. Once main has been red for :data:`MEND_AFTER`
and no open pull request names the failing test, this starts one delivery
whose brief carries the failing tests and their assertion text. That delivery
is exempt from the red-main hold, and only one runs until main is green.
How a delivery is started is the caller's choice (ADR-DEV-012).
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.core.main_runs import MainRun

#: How long main must stay red before a mend starts.
MEND_AFTER = dt.timedelta(minutes=5)

#: The event the start of a mend writes.
MEND_EVENT = "main.mend_started"


def mend_brief(run: MainRun) -> str:
    """The brief of the mend: each failing test with its assertion text."""
    messages = dict(run.failure_messages)
    lines = [f"Main is red on {run.sha[:12]}. Fix forward so these tests pass again:", ""]
    lines += [
        f"- `{test}`: {messages.get(test, 'no assertion text in the log')}" for test in run.failing_tests
    ]
    return "\n".join(lines)


def named_in_open_pr(tests: Sequence[str], open_prs: Sequence[str]) -> bool:
    """Whether an open pull request's title or body names one of the failing tests."""
    return any(test in text or test.split("::")[-1] in text for test in tests for text in open_prs)


class MainMend:
    """Start at most one fix-forward delivery for a red main."""

    def __init__(
        self,
        start: Callable[[str, Sequence[str]], str],
        open_prs: Callable[[], Sequence[str]],
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        """Hold how a delivery starts, how open PRs are read, and the clock."""
        self.start = start
        self.open_prs = open_prs
        self.now = now
        #: The running mend's issue; set until main is green again.
        self.running: str | None = None

    def due(self, red: Sequence[MainRun]) -> bool:
        """Whether a red stretch calls for a mend now."""
        if self.running is not None or not red or not red[-1].failing_tests:
            return False
        if self.now() - red[0].finished < MEND_AFTER:
            return False
        return not named_in_open_pr(red[-1].failing_tests, self.open_prs())

    def look(self, red: Sequence[MainRun], on_event: Callable[[str, dict[str, object]], None]) -> None:
        """Start the mend when it is due, and journal its start."""
        if not self.due(red):
            return
        newest = red[-1]
        self.running = self.start(mend_brief(newest), newest.failing_tests)
        on_event(MEND_EVENT, {"issue": self.running, "failing_tests": list(newest.failing_tests)})

    def exempt(self, issue_id: object) -> bool:
        """Whether an issue is the running mend, which the red-main hold lets through."""
        return self.running is not None and issue_id == self.running

    def green(self) -> None:
        """Main is green: the next red stretch may start its own mend."""
        self.running = None
