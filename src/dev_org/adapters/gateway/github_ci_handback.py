"""Read a delivery PR's red CI run on GitHub, and mark it partial (issue #1350).

The loop's red-CI step (``core.ci_handback``) only knows a callable that
answers, for one issue, its red run or None, and one that gives up on a PR.
These are those callables over the GitHub gateway: the issue's open delivery
pull request, its failed required jobs on the head, and whether a run is
still going.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.adapters.gateway.once_claims import state_claims
from dev_org.model.names.branches import (
    is_delivery_branch,
    is_diagnosis_branch,
    is_own_branch,
    issue_number_from_branch,
)
from dev_org.model.names.labels import (
    NEEDS_HUMAN_LABEL,
    NEEDS_SPLIT_LABEL,
    PARTIAL_LABEL,
    PRIORITY_LABELS,
    READY_LABEL,
)
from dev_org.model.results.red_runs import (
    OWNER_NOTE,
    RedRun,
    give_up_comment,
    partial_release_comment,
    red_run,
    relief_comment,
)
from dev_org.model.results.released_failures import failure_note, released_tests
from dev_org.model.results.rework_comments import Comment, comments_brief

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.model.board.board import BoardIssue


class CiReader(Protocol):
    """What the step reads and writes on the pull request."""

    def list_open_prs(self) -> list[dict[str, object]]:
        """The open pull requests, with branch and head commit."""
        ...

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        """The failed required jobs on the PR's head, with their log tail."""
        ...

    def checks_in_progress(self, *, pr: str) -> bool:
        """Whether a check on the PR's head is still running."""
        ...

    def mark_pr_draft(self, pr: str) -> None:
        """Turn the pull request back into a draft."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue or pull request."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Comment on an issue or pull request."""
        ...


class CiRerun(Protocol):
    """What the step needs before a hand-back: a rerun (issue #1383)."""

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        """Run a workflow run's failed jobs once more."""
        ...


class MainLogs(Protocol):
    """Main's latest failed job logs, whose test names the core reads (issue #1895)."""

    def main_failed_logs(self) -> list[str]:
        """The log tails of the failed jobs in main's latest finished run."""
        ...


def rerun_on(gateway: Callable[[], CiRerun]) -> Callable[[RedRun], None]:
    """Ask GitHub to rerun the failed jobs of a red run, once, before a hand-back."""
    reader = _opener(gateway)

    def rerun(red: RedRun) -> None:
        reader().rerun_failed_jobs(run_id=red.run_id)

    return rerun


def main_logs_on(gateway: Callable[[], MainLogs]) -> Callable[[], list[str]]:
    """Main's latest failed job logs, read when a red run is weighed.

    The core reads the failed tests' names from them (``ci_handback.main_failures_from``).
    """
    reader = _opener(gateway)

    def main_logs() -> list[str]:
        return reader().main_failed_logs()

    return main_logs


class ReworkComments(Protocol):
    """The comment reads a rework's brief needs (issue #3699)."""

    def rework_comments(self, *, pr: str, issue: str) -> list[Comment]:
        """Every comment and review on the pull request and its issue."""
        ...

    def commit_time(self, sha: str) -> str:
        """When a commit was made, as ISO 8601 time."""
        ...


def comments_on(gateway: Callable[[], ReworkComments]) -> Callable[[RedRun, str], str]:
    """What people wrote on a red PR and its issue since its head was pushed, as brief text."""
    reader = _opener(gateway)

    def comments(red: RedRun, issue: str) -> str:
        github = reader()
        written = github.rework_comments(pr=red.pr, issue=issue.removeprefix("GH-"))
        return comments_brief(written, github.commit_time(red.head_sha))

    return comments


def _opener[G](gateway: Callable[[], G]) -> Callable[[], G]:
    opened: list[G] = []

    def reader() -> G:
        if not opened:
            opened.append(gateway())
        return opened[0]

    return reader


def red_run_source(gateway: Callable[[], CiReader]) -> Callable[[BoardIssue], RedRun | None]:
    """The source the step asks; the gateway is opened at the first question."""
    reader = _opener(gateway)

    def source(issue: BoardIssue) -> RedRun | None:
        if not issue.has_open_pr:
            return None
        github = reader()
        number = issue.external_id.removeprefix("GH-")
        for pr in github.list_open_prs():
            branch = str(pr.get("branch") or "")
            if is_delivery_branch(branch) and branch.startswith(f"devorg/{number}-"):
                return _red(github, pr)
        return None

    return source


class OpenPrs(Protocol):
    """The one read letting go of a closed red draft needs (issue #1545)."""

    def list_open_prs(self) -> list[dict[str, object]]:
        """The open pull requests, each with its number."""
        ...


def open_prs_on(gateway: Callable[[], OpenPrs]) -> Callable[[], list[str]]:
    """The numbers of the open pull requests, for letting go of a closed red draft (issue #1545)."""

    def open_prs() -> list[str]:
        return [str(pr.get("number") or "") for pr in gateway().list_open_prs()]

    return open_prs


def red_prs_on(gateway: Callable[[], CiReader]) -> Callable[[], list[tuple[str, str]]]:
    """Every open delivery PR red on its head with nothing running, as ``(issue, pr)`` (issue #1493).

    A PR already labelled ``partial`` spent its turns, so it is left out here;
    ``red_partials_released_on`` closes it to free its issue (issue #1504).
    """

    def red_prs() -> list[tuple[str, str]]:
        github = gateway()
        found: list[tuple[str, str]] = []
        for pr in github.list_open_prs():
            branch = str(pr.get("branch") or "")
            labels = pr.get("labels")
            partial = isinstance(labels, list) and PARTIAL_LABEL in labels
            if partial or not is_delivery_branch(branch):
                continue
            red = _red(github, pr)
            if red is not None:
                found.append((issue_number_from_branch(branch) or "", red.pr))
        return found

    return red_prs


def red_without_engine_on(gateway: Callable[[], CiReader]) -> Callable[[], list[str]]:
    """Label each red PR on a dev-org branch that names no delivery for the owner; answer their numbers.

    On 27 December PR #5017 sat red on such a branch for 23 minutes (issue #4418).
    A flow diagnosis's branch goes to a delivery instead (``red_diagnosis_to_delivery_on``,
    issue #5441). One already labelled ``needs:human`` waits for the owner and is left alone.
    """

    def to_owner() -> list[str]:
        github = gateway()
        handed: list[str] = []
        for pr in github.list_open_prs():
            if not _engine_less(pr) or is_diagnosis_branch(str(pr.get("branch") or "")):
                continue
            if _red(github, pr) is None:
                continue
            number = str(pr.get("number") or "")
            github.add_issue_label(number, NEEDS_HUMAN_LABEL)
            github.add_issue_comment(number, OWNER_NOTE)
            handed.append(number)
        return handed

    return to_owner


def _engine_less(pr: Mapping[str, object]) -> bool:
    """Whether the PR is on dev-org's own branch that names no delivery, and the owner has not got it yet."""
    branch = str(pr.get("branch") or "")
    labels = pr.get("labels")
    held = isinstance(labels, list) and NEEDS_HUMAN_LABEL in labels
    return is_own_branch(branch) and not is_delivery_branch(branch) and not held


#: The title mark of the fix issue a red diagnosis PR is handed to (issue #5441).
DIAGNOSIS_FIX_MARK = "Fix the red diagnosis PR"
#: The priority of that fix issue: the first, like a mend of main (issue #6386).
DIAGNOSIS_FIX_PRIORITY = "prio:1"
#: The labels of that fix issue: a ready delivery with one priority, like a mend of main.
#: Without the priority the loop refused it on every look (issue #6386).
DIAGNOSIS_FIX_LABELS = ("type:delivery", "engine:claude-code", READY_LABEL, DIAGNOSIS_FIX_PRIORITY)
#: How far back a closed fix issue is looked for, to reopen it rather than file another.
DIAGNOSIS_FIX_LOOKBACK = timedelta(days=30)
#: The claims that let one merge pass alone file a red head's fix issue (issue #6386).
DIAGNOSIS_FIX_CLAIMS = state_claims("diagnosis-fix")


class DiagnosisFixBoard(CiReader, Protocol):
    """What handing a red diagnosis PR to a delivery needs on top of reading its CI (issue #5441)."""

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """File one issue; return its number."""
        ...

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        """The open issues with one label, each with its number and title."""
        ...

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        """The issues with one label closed since then, each with its number and title."""
        ...

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change an issue's state, title, body or labels."""
        ...


def diagnosis_fix_title(pr: str, head: str) -> str:
    """The fix issue's title; it names the PR and its red head, so one head is handed once."""
    return f"{DIAGNOSIS_FIX_MARK} #{pr} on {head[:7]}"


def diagnosis_fix_body(red: RedRun, branch: str) -> str:
    """The fix issue's body: the PR, its branch to push to, and the failed check."""
    return "\n".join(
        [
            "## Why",
            "",
            f"PR #{red.pr}, a flow diagnosis's fix, is red on its head `{red.head_sha}`.",
            f"Its required check `{red.check}` failed.",
            "No delivery owns its branch, so this issue hands it to one.",
            "",
            f"Push to branch: `{branch}`",
            "",
            "Push the fix to that branch, so the pull request keeps its number and its pictures.",
            "",
            "## Acceptance criteria",
            "",
            f"- [ ] 1. `{red.check}` passes on PR #{red.pr}'s head.",
            "",
            "## Expected files",
            "",
            "- tests/",
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


def red_diagnosis_to_delivery_on(
    gateway: Callable[[], DiagnosisFixBoard],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    claim: Callable[[str, datetime], bool] = DIAGNOSIS_FIX_CLAIMS,
) -> Callable[[], list[tuple[str, str, str]]]:
    """Hand each red diagnosis PR to a delivery's fix issue; answer ``(issue, pr, head)`` (issue #5441).

    On 28 December PR #5344 failed only on a newer lint rule of main, and the
    supervisor fixed it by hand. A red head already handed is skipped, so each
    red head is answered once; a PR the owner labelled ``needs:human`` is left alone.
    ``claim`` lets one pass alone write for a red head, so two passes that both
    miss the issue on a slow board still file it once (issue #6386).
    """

    def to_delivery() -> list[tuple[str, str, str]]:
        github = gateway()
        handed: list[tuple[str, str, str]] = []
        for pr in github.list_open_prs():
            branch = str(pr.get("branch") or "")
            if not is_diagnosis_branch(branch) or not _engine_less(pr):
                continue
            red = _red(github, pr)
            issue = None if red is None else _file_fix(github, red, branch, clock(), claim)
            if red is not None and issue is not None:
                handed.append((issue, red.pr, red.head_sha))
        return handed

    return to_delivery


@dataclass(frozen=True)
class _FixIssue:
    """A PR's fix issue as the board lists it; ``labels`` is None when the listing gives none."""

    number: str
    is_open: bool
    title: str
    labels: tuple[str, ...] | None


def _file_fix(
    github: DiagnosisFixBoard, red: RedRun, branch: str, now: datetime, claim: Callable[[str, datetime], bool]
) -> str | None:
    """File, reopen or retitle the PR's fix issue; None when this red head was handed already, or claimed."""
    title = diagnosis_fix_title(red.pr, red.head_sha)
    found = _fix_issue(github, red.pr, now)
    if found is not None and found.is_open and found.title == title:
        _give_priority(github, found)
        return None
    if not claim(f"{red.pr}@{red.head_sha}", now):
        return None
    body = diagnosis_fix_body(red, branch)
    if found is None:
        return github.create_issue(title=title, body=body, labels=DIAGNOSIS_FIX_LABELS, milestone=None)
    fields: dict[str, object] = {
        "state": "open",
        "title": title,
        "body": body,
        "labels": list(DIAGNOSIS_FIX_LABELS),
    }
    github.update_issue(found.number, fields)
    return found.number


def _give_priority(github: DiagnosisFixBoard, found: _FixIssue) -> None:
    """Give an open fix issue the fix priority when it has none, as those filed before issue #6386 had."""
    if found.labels is not None and not PRIORITY_LABELS.intersection(found.labels):
        github.add_issue_label(found.number, DIAGNOSIS_FIX_PRIORITY)


def _fix_issue(github: DiagnosisFixBoard, pr: str, now: datetime) -> _FixIssue | None:
    """The PR's fix issue, open first, or None."""
    mark = f"{DIAGNOSIS_FIX_MARK} #{pr} "
    label = DIAGNOSIS_FIX_LABELS[0]
    for is_open, issues in (
        (True, github.open_issues_labelled(label)),
        (False, github.closed_issues_labelled(label, now - DIAGNOSIS_FIX_LOOKBACK)),
    ):
        for issue in issues:
            title = str(issue.get("title") or "")
            if title.startswith(mark):
                return _FixIssue(str(issue.get("number") or ""), is_open, title, _labels(issue))
    return None


def _labels(issue: Mapping[str, object]) -> tuple[str, ...] | None:
    """The label names a listing gives for an issue, or None when it gives none."""
    labels = issue.get("labels")
    return tuple(str(label) for label in labels) if isinstance(labels, list) else None


def still_red_drafted_on(gateway: Callable[[], CiReader]) -> Callable[[str], bool]:
    """Draft a pull request only if it is still red on its head right now (issue #4273).

    On 25 Dec the sweep judged PR #4232 red on its old head, and drafted it at
    13.28 UTC, after its delivery had pushed a new head that turned green.
    Nothing took the green draft out of draft again.

    It answers whether it drafted the PR, so a skipped draft is tried again
    (issue #4574: PR #5163 was rerunning at 13.47 UTC on 27 December).
    """

    def draft(pr: str) -> bool:
        github = gateway()
        live = [p for p in github.list_open_prs() if str(p.get("number") or "") == pr]
        if not live or _red(github, live[0]) is None:
            return False
        github.mark_pr_draft(pr)
        return True

    return draft


class ReliefCloser(CiReader, Protocol):
    """What closing a red pull request no rework came for needs on top of reading its CI (issue #3625)."""

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change an issue's or pull request's fields, such as its state."""
        ...


def relieved_on(gateway: Callable[[], ReliefCloser]) -> Callable[[str, str, str, float], bool]:
    """Close a pull request still red on the head it went back on, keeping its branch (issue #3625).

    Given ``(issue, pr, head, waited_s)``, it answers whether the PR was closed.
    A PR with a new head, or no longer red, is left open.
    """

    def relieve(issue: str, pr: str, head: str, waited_s: float) -> bool:
        github = gateway()
        live = [p for p in github.list_open_prs() if str(p.get("number") or "") == pr]
        red = _red(github, live[0]) if live else None
        if red is None or (head and red.head_sha != head):
            return False
        comment = relief_comment(red, waited_s)
        github.add_issue_comment(pr, comment)
        github.update_issue(pr, {"state": "closed"})
        github.add_issue_comment(issue, comment)
        return True

    return relieve


class PartialReleaser(CiReader, Protocol):
    """What closing a red ``partial`` PR needs on top of reading its CI (issue #1504)."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """One issue, with its labels."""
        ...

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the PR's head, close the PR, and drop its branch."""
        ...


def red_partials_released_on(
    gateway: Callable[[], PartialReleaser], running: Callable[[str], bool] | None = None
) -> Callable[[], list[tuple[str, str]]]:
    """Close every ``partial`` delivery PR red on its head whose issue is ready, as ``(issue, pr)``.

    The red-PR sweep leaves a ``partial`` PR out, yet its open draft kept the
    picker off its issue, so the issue was never worked again (issue #1504).
    A green ``partial`` PR, or one still running, stays open. So does one whose
    issue a live delivery holds, as ``running`` answers: on 20 December PR #2188
    was closed under the delivery fixing it (issue #2196).
    """

    def release() -> list[tuple[str, str]]:
        github = gateway()
        released: list[tuple[str, str]] = []
        for pr in github.list_open_prs():
            partial = partial_pr(pr)
            if partial is not None and _release_if_red(github, partial, running):
                released.append((partial.issue, partial.number))
        return released

    return release


@dataclass(frozen=True)
class PartialPr:
    """A delivery pull request labelled ``partial``: its issue, number, branch and head."""

    issue: str
    number: str
    branch: str
    head: str


def partial_pr(pr: dict[str, object]) -> PartialPr | None:
    """The PR as a ``partial`` delivery PR, or None when it is not one (issue #2387)."""
    branch = str(pr.get("branch") or "")
    labels = pr.get("labels")
    if not (isinstance(labels, list) and PARTIAL_LABEL in labels and is_delivery_branch(branch)):
        return None
    issue = branch.removeprefix("devorg/").split("-", 1)[0]
    return PartialPr(issue, str(pr.get("number") or ""), branch, str(pr.get("head_sha") or ""))


def releases(*, held: bool, red_checks: list[str], ready: bool) -> bool:
    """Whether a ``partial`` PR is closed: not held, red on its head, and its issue ready (issue #2387)."""
    return not held and bool(red_checks) and ready


def _release_if_red(
    github: PartialReleaser, partial: PartialPr, running: Callable[[str], bool] | None
) -> bool:
    """Close ``partial`` when it is red and its issue ready; GitHub is asked only as far as needed."""
    held = (running is not None and running(partial.issue)) or github.checks_in_progress(pr=partial.number)
    jobs = [] if held else _red_jobs(github, partial.number, partial.head)
    checks = [str(job.get("name") or "") for job in jobs]
    issue = github.read_issue(partial.issue) if checks else {}
    if not releases(held=held, red_checks=checks, ready=_ready(issue)):
        return False
    _release(github, partial, jobs, str(issue.get("body") or ""))
    return True


def _release(github: PartialReleaser, partial: PartialPr, jobs: list[dict[str, object]], body: str) -> None:
    """Close the red ``partial`` PR, with a comment on it and on its issue."""
    comment = partial_release_comment(partial.number, [str(job.get("name") or "") for job in jobs])
    github.add_issue_comment(partial.number, comment)
    github.release_partial_pr(
        pr=partial.number, branch=partial.branch, head_sha=partial.head, issue=partial.issue
    )
    # The issue is told which tests failed, so the next attempt starts from them (issue #6848).
    tests = released_tests(str(job.get("log") or "") for job in jobs)
    github.add_issue_comment(partial.issue, comment + failure_note(tests, body))


def _red_jobs(github: CiReader, pr: str, head: str) -> list[dict[str, object]]:
    """The required jobs that failed on ``head``; none when the head is unknown."""
    if not head:
        return []
    jobs = [j for j in github.failed_check_jobs(pr=pr) if j.get("head_sha") == head]
    return [j for j in jobs if j.get("required") is not False]


def _ready(issue: Mapping[str, object]) -> bool:
    """Whether the issue carries the ready label, so releasing its draft lets it be picked."""
    labels = issue.get("labels")
    return isinstance(labels, list) and READY_LABEL in labels


def give_up_on(gateway: Callable[[], CiReader]) -> Callable[[RedRun], None]:
    """Mark a PR whose turns are spent: a ``partial`` draft with a comment naming the check."""
    reader = _opener(gateway)

    def give_up(red: RedRun) -> None:
        github = reader()
        github.mark_pr_draft(red.pr)
        github.add_issue_label(red.pr, PARTIAL_LABEL)
        github.add_issue_comment(red.pr, give_up_comment(red))

    return give_up


def holding_on(gateway: Callable[[], CiReader]) -> Callable[[str, str], None]:
    """Hold an issue for a split: ``needs:split`` and the comment that says why (issue #1560)."""
    reader = _opener(gateway)

    def hold(issue: str, comment: str) -> None:
        github = reader()
        github.add_issue_label(issue, NEEDS_SPLIT_LABEL)
        github.add_issue_comment(issue, comment)

    return hold


def _red(github: CiReader, pr: dict[str, object]) -> RedRun | None:
    number = str(pr.get("number") or "")
    head = str(pr.get("head_sha") or "")
    if github.checks_in_progress(pr=number):
        return None
    return red_run(pr=number, head_sha=head, jobs=github.failed_check_jobs(pr=number), in_progress=False)
