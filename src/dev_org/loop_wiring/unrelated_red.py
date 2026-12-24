"""Read a red pull request's failures on GitHub for the sweep's unrelated-failure check (issue #3829).

``core.unrelated_red`` decides whether a red pull request failed only in
tests it never touched; it knows only callables (ADR-DEV-012). These are
those callables over the GitHub adapter: the failed jobs on the head, the
files the pull request changes, each failing test file's text at the head,
and the issue filed for an unstable test.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.ci_handback import failing_tests
from dev_org.core.labels import READY_LABEL
from dev_org.core.unrelated_red import RedFailures, UnrelatedReds, file_of

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.gateway.github import GitHubAdapter

    Sink = Callable[[str, dict[str, object]], None]


def run_link(repo: str, job: dict[str, object]) -> str:
    """The address of one failed job's run attempt, as a person opens it."""
    return (
        f"https://github.com/{repo}/actions/runs/{job.get('run_id')}/attempts/{job.get('run_attempt') or 1}"
    )


def failures_from(repo: str, jobs: list[dict[str, object]], changed: list[str]) -> RedFailures | None:
    """The failures of a PR's failed jobs, without the test files' texts; None when nothing failed."""
    if not jobs:
        return None
    named = [failing_tests(str(job.get("log") or "")) for job in jobs]
    attempt = str(jobs[0].get("run_attempt") or 1)
    return RedFailures(
        tests=tuple(dict.fromkeys(test for tests in named for test in tests)),
        changed=tuple(changed),
        texts={},
        link=run_link(repo, jobs[0]),
        rerun=attempt.isdigit() and int(attempt) > 1,
        unnamed=any(not tests for tests in named),
    )


def red_failures_on(board: Callable[[], GitHubAdapter]) -> Callable[[str], RedFailures | None]:
    """The sweep's reader of one red PR's failures, changed files and failing test files."""

    def read(pr: str) -> RedFailures | None:
        github = board()
        found = failures_from(github.repo, github.failed_check_jobs(pr=pr), github.pr_files(pr=pr))
        if found is None or found.unnamed:
            return found
        paths = sorted({file_of(test) for test in found.tests})
        texts = github.pr_file_texts(pr=pr, paths=paths)
        return replace(found, texts={path: after for path, (_b, after) in texts.items()})

    return read


def unstable_filer_on(board: Callable[[], GitHubAdapter]) -> Callable[[str, str], str]:
    """Files the unstable-test issue, or answers the open one already titled so."""

    def file(title: str, body: str) -> str:
        github = board()
        return github.open_issue_titled(title) or github.create_issue(
            title=title, body=body, labels=(READY_LABEL,), milestone=None
        )

    return file


def unrelated_on(
    board: Callable[[], GitHubAdapter], emit: Sink, rerun: Callable[[str], object]
) -> UnrelatedReds:
    """The sweep's unrelated-failure check over GitHub, rerunning through the sweep's own first rerun."""
    return UnrelatedReds(
        failures=red_failures_on(board),
        rerun=lambda issue, _pr: rerun(issue),
        file=unstable_filer_on(board),
        emit=emit,
    )
