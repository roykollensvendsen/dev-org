"""Read a delivery PR's red CI run on GitHub, and mark it partial (issue #1350).

The loop's red-CI step (``core.ci_handback``) only knows a callable that
answers, for one issue, its red run or None, and one that gives up on a PR.
These are those callables over the GitHub gateway: the issue's open delivery
pull request, its failed required jobs on the head, and whether a run is
still going.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.board import READY_LABEL
from dev_org.core.branches import is_delivery_branch
from dev_org.core.ci_handback import RedRun, failing_tests, give_up_comment, red_run
from dev_org.core.labels import NEEDS_SPLIT_LABEL, PARTIAL_LABEL
from dev_org.core.red_from_main import RedEvidence
from dev_org.core.red_pr_sweep import partial_release_comment

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.board import BoardIssue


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
    """What the step needs before a hand-back: a rerun and main's failures (issue #1383)."""

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        """Run a workflow run's failed jobs once more."""
        ...

    def main_failed_tests(self) -> list[str]:
        """The tests main's latest finished run failed."""
        ...


def rerun_on(gateway: Callable[[], CiRerun]) -> Callable[[RedRun], None]:
    """Ask GitHub to rerun the failed jobs of a red run, once, before a hand-back."""
    reader = _opener(gateway)

    def rerun(red: RedRun) -> None:
        reader().rerun_failed_jobs(run_id=red.run_id)

    return rerun


def main_failures_on(gateway: Callable[[], CiRerun]) -> Callable[[], list[str]]:
    """The tests main's latest run failed, read when a red run is weighed."""
    reader = _opener(gateway)

    def main_failures() -> list[str]:
        return reader().main_failed_tests()

    return main_failures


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
                found.append((branch.removeprefix("devorg/").split("-", 1)[0], red.pr))
        return found

    return red_prs


class PartialReleaser(CiReader, Protocol):
    """What closing a red ``partial`` PR needs on top of reading its CI (issue #1504)."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """One issue, with its labels."""
        ...

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the PR's head, close the PR, and drop its branch."""
        ...


def red_partials_released_on(gateway: Callable[[], PartialReleaser]) -> Callable[[], list[tuple[str, str]]]:
    """Close every ``partial`` delivery PR red on its head whose issue is ready, as ``(issue, pr)``.

    The red-PR sweep leaves a ``partial`` PR out, yet its open draft kept the
    picker off its issue, so the issue was never worked again (issue #1504).
    A green ``partial`` PR, or one still running, stays open.
    """

    def release() -> list[tuple[str, str]]:
        github = gateway()
        released: list[tuple[str, str]] = []
        for pr in github.list_open_prs():
            branch = str(pr.get("branch") or "")
            labels = pr.get("labels")
            if not (isinstance(labels, list) and PARTIAL_LABEL in labels and is_delivery_branch(branch)):
                continue
            issue = branch.removeprefix("devorg/").split("-", 1)[0]
            number = str(pr.get("number") or "")
            head = str(pr.get("head_sha") or "")
            if github.checks_in_progress(pr=number):
                continue
            checks = [
                str(j.get("name") or "")
                for j in github.failed_check_jobs(pr=number)
                if j.get("head_sha") == head
            ]
            issue_labels = github.read_issue(issue).get("labels")
            if not head or not checks or not (isinstance(issue_labels, list) and READY_LABEL in issue_labels):
                continue
            comment = partial_release_comment(number, checks)
            github.add_issue_comment(number, comment)
            github.release_partial_pr(pr=number, branch=branch, head_sha=head, issue=issue)
            github.add_issue_comment(issue, comment)
            released.append((issue, number))
        return released

    return release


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


class BaseReader(Protocol):
    """What weighing a red PR against the main it ran on reads, and the update it asks (issue #1816)."""

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        """The failed required jobs on the PR's head, with their log tail."""
        ...

    def pr_base_commit(self, *, pr: str) -> str:
        """The main commit the PR's head was built on."""
        ...

    def main_failed_tests_on(self, sha: str) -> list[str]:
        """The tests main's run on one commit failed."""
        ...

    def rebase_pr(self, *, pr: str) -> bool:
        """Bring the PR's branch up to date with main; False on a conflict."""
        ...


def red_evidence_on(gateway: Callable[[], BaseReader]) -> Callable[[str], RedEvidence | None]:
    """A red PR's failing tests beside main's failures on its base commit (issue #1816)."""

    def evidence(pr: str) -> RedEvidence | None:
        github = gateway()
        logs = [str(job.get("log") or "") for job in github.failed_check_jobs(pr=pr)]
        tests = tuple(dict.fromkeys(test for log in logs for test in failing_tests(log)))
        if not tests:
            return None
        base = github.pr_base_commit(pr=pr)
        if not base:
            return None
        return RedEvidence(tests=tests, base_sha=base, base_tests=tuple(github.main_failed_tests_on(base)))

    return evidence


def update_branch_on(gateway: Callable[[], BaseReader]) -> Callable[[str], bool]:
    """Bring a PR's branch up to date with main, which runs its checks again (issue #1816)."""

    def update(pr: str) -> bool:
        return gateway().rebase_pr(pr=pr)

    return update


def _red(github: CiReader, pr: dict[str, object]) -> RedRun | None:
    number = str(pr.get("number") or "")
    head = str(pr.get("head_sha") or "")
    if github.checks_in_progress(pr=number):
        return None
    return red_run(pr=number, head_sha=head, jobs=github.failed_check_jobs(pr=number), in_progress=False)
