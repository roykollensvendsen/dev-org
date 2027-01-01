"""Recognise local checks that fail the same way on every issue (DEL-R64, issue #5602).

When the fault lies in the hub or in main, not in the issue, attempt after
attempt on issue after issue fails its local checks on the same check and
the same first failing test. :func:`same_check_failure` looks at the ends of
the latest attempts and says so once three different issues in a row show
it. It only recognises the pattern; pausing the loop is the caller's job.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The kind of finding this module gives.
KIND = "same_check_failure"

#: How many different issues in a row make the pattern.
ISSUES_NEEDED = 3


@dataclass(frozen=True)
class AttemptEnd:
    """How one attempt ended, as far as its local checks go (DEL-R63).

    ``check`` is the local check that failed, empty when the checks passed or
    never ran. ``tests`` are its failing tests, first one first, and
    ``error`` is the first failing test's first error line.
    """

    issue: str
    check: str = ""
    tests: tuple[str, ...] = ()
    error: str = ""

    @property
    def key(self) -> tuple[str, str] | None:
        """The check and first failing test two ends are compared by, or None."""
        if not self.check or not self.tests:
            return None
        return (self.check, self.tests[0])


@dataclass(frozen=True)
class SameCheckFailure:
    """One check failing on one test across different issues in a row."""

    check: str
    test: str
    error: str
    failed_tests: int
    issues: tuple[str, ...]
    kind: str = KIND

    def line(self) -> str:
        """The finding in the words of DEL-E12, as `local checks: 2 tests failed`."""
        noun = "test" if self.failed_tests == 1 else "tests"
        seen = ", ".join(f"#{issue.lstrip('#')}" for issue in self.issues)
        head = f"local checks: {self.failed_tests} {noun} failed"
        cause = f"{self.test}: {self.error}" if self.error else self.test
        return f"{head} in {self.check} ({cause}), seen on {seen}"


def _trailing_run(ends: Sequence[AttemptEnd]) -> list[AttemptEnd]:
    """The newest ends, newest first, that failed the same way as the newest one."""
    if not ends or ends[-1].key is None:
        return []
    key = ends[-1].key
    run: list[AttemptEnd] = []
    for end in reversed(ends):
        if end.key != key:
            break
        run.append(end)
    return run


def _issues_in_order(run: Sequence[AttemptEnd]) -> tuple[str, ...]:
    """The different issues of a run, oldest first."""
    seen: list[str] = []
    for end in reversed(run):
        if end.issue not in seen:
            seen.append(end.issue)
    return tuple(seen)


def same_check_failure(ends: Sequence[AttemptEnd], needed: int = ISSUES_NEEDED) -> SameCheckFailure | None:
    """The finding when the latest ends show the pattern, else None.

    ``ends`` are the ends of the latest attempts, oldest first. The pattern is
    an unbroken run at the newest end of attempts failing on the same check
    and the same first test, spread over at least ``needed`` different issues.
    """
    run = _trailing_run(ends)
    issues = _issues_in_order(run)
    if len(issues) < needed:
        return None
    newest = run[0]
    return SameCheckFailure(newest.check, newest.tests[0], newest.error, len(newest.tests), issues)
