"""Which checks of a pull request and of main count as failed (issue #2353).

The CI handback, the rerun and the red pull request sweep all act on the
answers of ``failed_check_jobs`` and ``main_failed_logs``. These tests pin
those answers for every check state, so the functions can be reshaped
without changing what they return.
"""

from __future__ import annotations

from typing import Any

import pytest

from dev_org.adapters.gateway.github.ci import GitHubCiMixin

#: One check run per state: (id, name, status, conclusion).
_CHECKS: list[tuple[int, str, str, str | None]] = [
    (1, "passed", "completed", "success"),
    (2, "failed", "completed", "failure"),
    (3, "cancelled", "completed", "cancelled"),
    (4, "skipped", "completed", "skipped"),
    (5, "running", "in_progress", None),
    (6, "timed-out", "completed", "timed_out"),
    (7, "startup", "completed", "startup_failure"),
    (8, "not-required", "completed", "failure"),
    (9, "neutral", "completed", "neutral"),
]

_REQUIRED = frozenset(name for _, name, _, _ in _CHECKS if name != "not-required")


def _check_run(check: tuple[int, str, str, str | None]) -> dict[str, Any]:
    ident, name, status, conclusion = check
    return {"id": ident, "name": name, "status": status, "conclusion": conclusion}


def _job(ident: int) -> dict[str, Any]:
    return {
        "id": ident,
        "run_id": 70 + ident,
        "run_attempt": 2,
        "steps": [
            {"name": "Set up job", "conclusion": "success"},
            {"name": "Run tests", "conclusion": "failure"},
            {"name": "Upload", "conclusion": "skipped"},
            "not a step",
        ],
    }


class _CannedGitHub(GitHubCiMixin):
    """The GitHub mixin over canned answers for every check state."""

    repo = "o/r"

    def __init__(self, *, required: frozenset[str], main_conclusion: str | None = "failure") -> None:
        self.required = required
        self.main_conclusion = main_conclusion

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        if path == "/repos/o/r/pulls/11":
            return {"head": {"sha": "abc123"}}
        if path == "/repos/o/r/pulls/12":
            return {"head": None}
        if "/check-runs" in path:
            return {"check_runs": [*map(_check_run, _CHECKS), "not a run"]}
        if path.startswith("/repos/o/r/actions/jobs/"):
            return _job(int(path.rsplit("/", 1)[1]))
        if "/actions/runs?" in path:
            return self._main_runs()
        if path == "/repos/o/r/actions/runs/500/jobs?per_page=100":
            return {"jobs": [*map(_check_run, _CHECKS), "not a job"]}
        raise AssertionError(path)

    def _main_runs(self) -> dict[str, Any]:
        if self.main_conclusion is None:
            return {"workflow_runs": []}
        return {"workflow_runs": [{"id": 500, "conclusion": self.main_conclusion}]}

    def _required_check_names(self) -> frozenset[str]:
        return self.required

    def _raw(self, method: str, path: str) -> str:
        del method
        return f"log of {path.split('/')[-2]}"


def test_a_pr_counts_failed_timed_out_and_startup_failures_among_required_checks() -> None:
    jobs = _CannedGitHub(required=_REQUIRED).failed_check_jobs(pr="11")

    assert [job["name"] for job in jobs if job.get("required") is not False] == [
        "failed",
        "timed-out",
        "startup",
    ]


def test_a_failed_check_no_rule_requires_comes_last_marked_with_its_whole_log() -> None:
    """A test group behind CI's required gate names the failed test, so it is read too (issue #3483)."""
    jobs = _CannedGitHub(required=_REQUIRED).failed_check_jobs(pr="11")

    assert [(job["name"], job.get("required")) for job in jobs][-1] == ("not-required", False)
    assert jobs[-1]["log"]


def test_a_pr_counts_every_failed_check_when_no_check_is_required() -> None:
    jobs = _CannedGitHub(required=frozenset()).failed_check_jobs(pr="11")

    assert [job["name"] for job in jobs] == ["failed", "timed-out", "startup", "not-required"]


def test_a_failed_pr_job_carries_its_run_attempt_failed_steps_and_log() -> None:
    jobs = _CannedGitHub(required=_REQUIRED).failed_check_jobs(pr="11")

    assert jobs[0] == {
        "name": "failed",
        "job_id": "2",
        "run_id": "72",
        "run_attempt": 2,
        "head_sha": "abc123",
        "failed_steps": ["Run tests"],
        "log": "log of 2",
    }


def test_a_pr_without_a_head_has_no_failed_jobs() -> None:
    assert _CannedGitHub(required=_REQUIRED).failed_check_jobs(pr="12") == []


def test_main_reads_the_logs_of_failed_timed_out_and_startup_jobs_required_or_not() -> None:
    logs = _CannedGitHub(required=_REQUIRED).main_failed_logs()

    assert logs == ["log of 2", "log of 6", "log of 7", "log of 8"]


@pytest.mark.parametrize("conclusion", ["success", "cancelled", "skipped", "neutral", None])
def test_main_has_no_failed_logs_unless_its_latest_run_failed(conclusion: str | None) -> None:
    assert _CannedGitHub(required=_REQUIRED, main_conclusion=conclusion).main_failed_logs() == []


@pytest.mark.parametrize("conclusion", ["timed_out", "startup_failure"])
def test_main_reads_failed_logs_when_its_latest_run_timed_out_or_never_started(conclusion: str) -> None:
    logs = _CannedGitHub(required=_REQUIRED, main_conclusion=conclusion).main_failed_logs()

    assert logs == ["log of 2", "log of 6", "log of 7", "log of 8"]
