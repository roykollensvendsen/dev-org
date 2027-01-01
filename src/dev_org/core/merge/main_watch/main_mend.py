"""Start one fix-forward delivery when main stays red (issue #4176).

On 25.12 main stayed red for twenty minutes: the watch held every lane but
started nothing to mend it. Once main has been red for :data:`MEND_AFTER`
and no open pull request names the failing test, this starts one delivery
whose brief carries the failing tests and their assertion text. That delivery
is exempt from the red-main hold, and only one runs until main is green.
How a delivery is started is the caller's choice (ADR-DEV-012).

An open issue that already names the failing test, such as the watch's own
"Main is red" issue, is taken as the mend, and nothing more is filed
(issue #4429): on 25.12 the mend filed a second issue for one red run.

Once the mend has landed and main is green, it files one lesson that says why
main turned red (issue #4423, :mod:`dev_org.core.merge.main_watch.main_lesson`).
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_lesson import lesson_for

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.results.main_runs import MainRun, Merge

#: How long main must stay red before a mend starts.
MEND_AFTER = dt.timedelta(minutes=5)

#: The event the start of a mend writes.
MEND_EVENT = "main.mend_started"

#: The event taking an open issue as the mend writes, instead of filing a second one.
MEND_TAKEN_EVENT = "main.mend_taken"

#: The event the filing of a lesson writes.
LESSON_EVENT = "main.lesson_filed"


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


def naming_issue(tests: Sequence[str], open_issues: Sequence[tuple[str, str]]) -> str | None:
    """The number of the first open ``(number, title)`` issue whose title names a failing test."""
    return next((number for number, title in open_issues if named_in_open_pr(tests, [title])), None)


class MainMend:
    """Start at most one fix-forward delivery for a red main."""

    def __init__(
        self,
        start: Callable[[str, Sequence[str]], str],
        open_prs: Callable[[], Sequence[str]],
        now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        file_lesson: Callable[[str, str], str] | None = None,
        open_issues: Callable[[], Sequence[tuple[str, str]]] = tuple,
    ) -> None:
        """Hold how a delivery starts, how open PRs and red-main issues are read, the clock, the lesson."""
        self.start = start
        self.open_prs = open_prs
        self.now = now
        self.file_lesson = file_lesson
        #: The open red-main issues as ``(number, title)``; one that names the test is the mend.
        self.open_issues = open_issues
        #: The running mend's issue; set until main is green again.
        self.running: str | None = None
        #: The red stretch the running mend was started for, and the merges in it.
        self._stretch: tuple[tuple[MainRun, ...], tuple[Merge, ...]] = ((), ())
        #: The lesson titles already filed, so one red stretch gets one lesson.
        self._lessons: set[str] = set()

    def due(self, red: Sequence[MainRun]) -> bool:
        """Whether a red stretch calls for a mend now."""
        if self.running is not None or not red or not red[-1].failing_tests:
            return False
        if self.now() - red[0].finished < MEND_AFTER:
            return False
        return not named_in_open_pr(red[-1].failing_tests, self.open_prs())

    def look(
        self,
        red: Sequence[MainRun],
        on_event: Callable[[str, dict[str, object]], None],
        merges: Sequence[Merge] = (),
    ) -> None:
        """Start the mend when it is due, journal its start, and keep the stretch it mends."""
        if self.running is not None:
            self._stretch = (tuple(red), tuple(merges))
        if not self.due(red):
            return
        self._stretch = (tuple(red), tuple(merges))
        newest = red[-1]
        failing = list(newest.failing_tests)
        taken = naming_issue(failing, self.open_issues())
        if taken is not None:
            self.running = taken
            on_event(MEND_TAKEN_EVENT, {"issue": taken, "failing_tests": failing})
            return
        self.running = self.start(mend_brief(newest), newest.failing_tests)
        on_event(MEND_EVENT, {"issue": self.running, "failing_tests": failing})

    def exempt(self, issue_id: object) -> bool:
        """Whether an issue is the running mend, which the red-main hold lets through."""
        return self.running is not None and issue_id == self.running

    def green(self, on_event: Callable[[str, dict[str, object]], None] | None = None) -> None:
        """Main is green: file the lesson of a landed mend, and let the next red stretch mend."""
        if self.running is not None:
            self._file_lesson(on_event)
        self.running = None
        self._stretch = ((), ())

    def _file_lesson(self, on_event: Callable[[str, dict[str, object]], None] | None) -> None:
        """File one lesson for the mended red stretch, never twice for the same one."""
        lesson = lesson_for(*self._stretch)
        if self.file_lesson is None or lesson is None or lesson[0] in self._lessons:
            return
        self._lessons.add(lesson[0])
        number = self.file_lesson(*lesson)
        if on_event is not None:
            on_event(LESSON_EVENT, {"issue": number, "mend": self.running, "title": lesson[0]})
