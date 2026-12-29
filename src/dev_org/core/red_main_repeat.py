"""Reopen a red-main issue when the same test fails again (issue #5827).

A test that fails now and then turns main red, the next green run closes the
watch's issue before any lane takes it, and the test is never fixed. This
module is the rule for that, and only the rule: when a new red names a test
that a watch issue closed within the last week also named, that issue is
reopened and marked flaky, and a green run no longer closes it. Only the merge
of its fix does, through the ``Closes`` line of the fix's pull request.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Protocol

from dev_org.core.main_runs import ClosedIssue

__all__ = ["ClosedIssue", "RepeatIssues", "reopen_for"]

if TYPE_CHECKING:
    from collections.abc import Sequence

#: How far back a closed watch issue is reopened rather than a new one filed.
REOPEN_WITHIN = dt.timedelta(days=7)

#: The heading that marks a reopened issue flaky; a green run leaves it open.
FLAKY_HEADING = "## Flaky"

_FAILING_HEADING = "## Failing tests"


class RepeatIssues(Protocol):
    """What the rule needs from the board host to find, read and reopen watch issues."""

    def closed_main_issues(self, mark: str, since: dt.datetime) -> Sequence[ClosedIssue]:
        """The issues titled with ``mark`` that were closed after ``since``."""
        ...

    def main_issue_body(self, number: str) -> str:
        """The body of one issue."""
        ...

    def reopen_main_issue(self, number: str, *, body: str, comment: str) -> None:
        """Replace an issue's body, comment on it, and reopen it."""
        ...


def named_tests(body: str) -> set[str]:
    """The tests a watch issue's body names under its failing-tests heading."""
    if _FAILING_HEADING not in body:
        return set()
    section = body.split(_FAILING_HEADING, 1)[1].split("\n## ", 1)[0]
    lines = [line for line in section.splitlines() if line.startswith("- `")]
    return {line.split("`")[1] for line in lines}


def to_reopen(closed: Sequence[ClosedIssue], failing: Sequence[str], now: dt.datetime) -> ClosedIssue | None:
    """The newest issue closed within the week that names one of the failing tests."""
    recent = [issue for issue in closed if now - issue.closed <= REOPEN_WITHIN]
    matches = [issue for issue in recent if named_tests(issue.body) & set(failing)]
    return max(matches, key=lambda issue: issue.closed, default=None)


def is_flaky(body: str) -> bool:
    """Whether an issue's body carries the flaky mark."""
    return FLAKY_HEADING in body.splitlines()


def flaky_body(body: str, tests: Sequence[str], sha: str) -> str:
    """The body with the flaky mark set before its failing tests, once."""
    if is_flaky(body):
        return body
    again = ", ".join(f"`{test}`" for test in tests)
    section = (
        f"{FLAKY_HEADING}\n\n{again} failed again on main at {sha[:12]} after a green run closed "
        "this issue, so the test is flaky. A green run no longer closes this issue; "
        "only the merge of its fix does.\n\n"
    )
    if _FAILING_HEADING not in body:
        return f"{body}\n\n{section}".rstrip() + "\n"
    head, tail = body.split(_FAILING_HEADING, 1)
    return f"{head}{section}{_FAILING_HEADING}{tail}"


def reopen_note(tests: Sequence[str], sha: str) -> str:
    """The comment that reopens a watch issue."""
    again = ", ".join(f"`{test}`" for test in tests)
    return f"Main is red again at {sha[:12]}: {again} failed again. The watch reopens this issue as flaky."


def reopen_for(
    issues: RepeatIssues, mark: str, failing: Sequence[str], *, sha: str, now: dt.datetime
) -> str | None:
    """Reopen the recent watch issue naming a failing test; return its number, or None.

    Only a named test counts: a run that names just its workflow says nothing
    about which test failed, so two such reds are not the same failure.
    """
    tests = [name for name in failing if "::" in name]
    if not tests:
        return None
    match = to_reopen(issues.closed_main_issues(mark, now - REOPEN_WITHIN), tests, now)
    if match is None:
        return None
    again = sorted(named_tests(match.body) & set(tests))
    issues.reopen_main_issue(
        match.number, body=flaky_body(match.body, again, sha), comment=reopen_note(again, sha)
    )
    return match.number
