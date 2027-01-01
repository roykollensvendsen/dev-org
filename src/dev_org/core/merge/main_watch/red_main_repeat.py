"""Reopen a red-main issue when the same test fails again (issue #5827).

A test that fails now and then turns main red, the next green run closes the
watch's issue before any lane takes it, and the test is never fixed. This
module is the rule for that, and only the rule: when a new red names a test
that a watch issue closed within the last week also named, that issue is
reopened and marked flaky, and a green run no longer closes it. Only the merge
of its fix does, through the ``Closes`` line of the fix's pull request.
A red on a commit older than the one that closed the issue says nothing
about the fix, so it reopens nothing (issue #5904).
A green run whose commits since the red one left the failing test unchanged
proves nothing either: the open issue is marked flaky instead of closed (issue #5950).
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.main_watch.main_watch import files_point_to
from dev_org.model.results.main_runs import ClosedIssue

__all__ = ["ClosedIssue", "RepeatIssues", "closing_merge", "holds_fix", "match_for", "reopen"]

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.results.main_runs import MainRun, Merge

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

    def mark_main_issue_flaky(self, number: str, *, body: str, comment: str) -> None:
        """Replace an open issue's body, label it flaky, and comment on it (issue #5950)."""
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
    return _with_section(body, section)


def _with_section(body: str, section: str) -> str:
    """The body with a section put before its failing tests, or at its end without them."""
    if _FAILING_HEADING not in body:
        return f"{body}\n\n{section}".rstrip() + "\n"
    head, tail = body.split(_FAILING_HEADING, 1)
    return f"{head}{section}{_FAILING_HEADING}{tail}"


def green_flaky_body(body: str, tests: Sequence[str], sha: str) -> str:
    """The body with the flaky mark a green run sets when the failing test was not changed (issue #5950)."""
    if is_flaky(body):
        return body
    named = ", ".join(f"`{test}`" for test in tests)
    section = (
        f"{FLAKY_HEADING}\n\nMain passed at {sha[:12]}, but no merge since the red run changed "
        f"{named}, so the test is flaky. A green run does not close this issue; "
        "only the merge of its fix does.\n\n"
    )
    return _with_section(body, section)


def green_flaky_note(tests: Sequence[str], sha: str) -> str:
    """The comment that keeps a watch issue open at green (issue #5950)."""
    named = ", ".join(f"`{test}`" for test in tests)
    return (
        f"Main is green at {sha[:12]}, but no merge since the red run changed {named}. "
        "Green alone does not fix a test that fails only sometimes, "
        "so the watch keeps this issue open as flaky."
    )


def _landed(run: MainRun, merges: Sequence[Merge]) -> dt.datetime:
    """When a run's commit came onto main: its merge, or when the run was made."""
    return {merge.sha: merge.merged for merge in merges}.get(run.sha, run.made)


def last_red_before(runs: Sequence[MainRun], green: MainRun) -> MainRun | None:
    """The newest failing run made before a green one, or None when the read holds none."""
    reds = [run for run in runs if run.verdict and not run.green and run.made < green.made]
    return max(reds, key=lambda run: run.made, default=None)


def changed_since(red: MainRun, green: MainRun, merges: Sequence[Merge], tests: Sequence[str]) -> bool:
    """Whether a merge after the red commit, up to the green one, changed a failing test or its module."""
    start, end = _landed(red, merges), _landed(green, merges)
    between = [merge for merge in merges if start < merge.merged <= end]
    return any(files_point_to(merge.files, tests) for merge in between)


def reopen_note(tests: Sequence[str], sha: str) -> str:
    """The comment that reopens a watch issue."""
    again = ", ".join(f"`{test}`" for test in tests)
    return f"Main is red again at {sha[:12]}: {again} failed again. The watch reopens this issue as flaky."


def match_for(
    issues: RepeatIssues, mark: str, failing: Sequence[str], *, now: dt.datetime
) -> ClosedIssue | None:
    """The recent watch issue naming a failing test, or None.

    Only a named test counts: a run that names just its workflow says nothing
    about which test failed, so two such reds are not the same failure.
    """
    tests = [name for name in failing if "::" in name]
    if not tests:
        return None
    return to_reopen(issues.closed_main_issues(mark, now - REOPEN_WITHIN), tests, now)


def reopen(issues: RepeatIssues, match: ClosedIssue, failing: Sequence[str], *, sha: str) -> str:
    """Reopen a matched watch issue as flaky; return its number."""
    again = sorted(named_tests(match.body) & set(failing))
    issues.reopen_main_issue(
        match.number, body=flaky_body(match.body, again, sha), comment=reopen_note(again, sha)
    )
    return match.number


def closing_merge(closed: ClosedIssue, merges: Sequence[Merge]) -> Merge | None:
    """The merge that closed an issue: the last one into main at or before it closed (issue #5904)."""
    before = [merge for merge in merges if merge.merged <= closed.closed]
    return max(before, key=lambda merge: merge.merged, default=None)


def holds_fix(red: MainRun, fix: Merge | None, closed: ClosedIssue, merges: Sequence[Merge]) -> bool:
    """Whether a red run's commit contains the commit that closed the issue (issue #5904).

    Main is a line of merges and its runs are made in commit order, so a red
    commit holds the fix when it is the fix, or came onto main at or after it.
    Without a known fix, the run must be made after the issue closed.
    """
    if fix is None:
        return red.made >= closed.closed
    landed = {merge.sha: merge.merged for merge in merges}.get(red.sha, red.made)
    return red.sha == fix.sha or landed >= fix.merged
