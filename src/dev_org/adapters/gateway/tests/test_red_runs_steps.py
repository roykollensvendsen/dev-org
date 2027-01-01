"""Whether a pull request's run is red: every way the decision can go (issue #2990).

``tests/test_red_runs.py`` pins the fields of the failure that is given. Here
each branch of the decision is asked twice: of the rule itself, and through
the reader the delivery loop uses on GitHub's answers.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from dev_org.adapters.gateway.github_ci_handback import red_run_source
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.red_runs import RedRun, red_run

HEAD = "a" * 40
OLDER = "b" * 40
_ISSUE = BoardIssue(external_id="GH-5", title="Improve the docs", has_open_pr=True)


def _job(name: str, head_sha: object, **ids: object) -> dict[str, object]:
    """One failed job, as the GitHub gateway reports it."""
    return {"name": name, "head_sha": head_sha, **ids}


def _red(check: str, run_id: str) -> RedRun:
    """The red run expected for a failed check on the newest commit."""
    return RedRun(pr="7", check=check, run_id=run_id, head_sha=HEAD)


@dataclass(frozen=True)
class _GitHub:
    """One open delivery pull request, its failed jobs, and whether a check still runs."""

    head_sha: str = HEAD
    running: bool = False
    jobs: list[dict[str, object]] = field(default_factory=list)

    def list_open_prs(self) -> list[dict[str, object]]:
        """The one pull request."""
        return [{"number": "7", "branch": "devorg/5-improve-the-docs", "head_sha": self.head_sha}]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        """The failed jobs."""
        del pr
        return self.jobs

    def checks_in_progress(self, *, pr: str) -> bool:
        """Whether a check still runs."""
        del pr
        return self.running

    def mark_pr_draft(self, pr: str) -> None:
        """Reading a run never changes the pull request."""
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Reading a run never sets a label."""
        raise AssertionError(external_id, label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Reading a run never comments."""
        raise AssertionError(external_id, body)


@pytest.mark.parametrize(
    ("github", "expected"),
    [
        pytest.param(_GitHub(running=True, jobs=[_job("lint", HEAD)]), None, id="still running"),
        pytest.param(_GitHub(head_sha="", jobs=[_job("lint", "")]), None, id="newest commit unknown"),
        pytest.param(_GitHub(), None, id="no failed job"),
        pytest.param(
            _GitHub(jobs=[_job("lint", OLDER), _job("types", None)]), None, id="none on the newest commit"
        ),
        pytest.param(
            _GitHub(
                jobs=[_job("lint", OLDER), _job("types", HEAD, run_id=12, job_id=34), _job("tests", HEAD)]
            ),
            _red("types", "12"),
            id="first failure on the newest commit",
        ),
        pytest.param(
            _GitHub(jobs=[_job("types", HEAD, job_id=34)]), _red("types", "34"), id="job without a run id"
        ),
    ],
)
def test_each_way_a_run_is_judged_red_or_not(github: _GitHub, expected: RedRun | None) -> None:
    """The rule and the loop's reader of GitHub give the same answer on every branch."""
    judged = red_run(pr="7", head_sha=github.head_sha, jobs=github.jobs, in_progress=github.running)
    assert judged == expected
    assert red_run_source(lambda: github)(_ISSUE) == expected
