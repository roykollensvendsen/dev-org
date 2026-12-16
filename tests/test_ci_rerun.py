"""A CI run that failed in setting up is rerun once, a test failure never (issue #1076).

On 16.12 a required check failed because GitHub's runner could not pull the
database image from Docker Hub; the merge pass passed the PR over as red and
it waited for a person to rerun it. These tests drive the merge pass against
a stand-in GitHub that reports the failed jobs and records each rerun.
"""

from __future__ import annotations

from typing import Any

from dev_org.core.ci_rerun import classify_job
from dev_org.core.merge import MergePolicy, MergeService, MergeState, PullRequest
from dev_org.gateway.github_ci import GitHubCiMixin

IMAGE_PULL_LOG = (
    "Initialize containers\n"
    "Error response from daemon: failed to resolve reference "
    '"docker.io/library/postgres:16": failed to fetch oauth token\n'
)


def _job(
    *, attempt: int = 1, failed_steps: tuple[str, ...] = ("Initialize containers",), log: str = ""
) -> dict[str, object]:
    return {
        "name": "tests (2)",
        "job_id": "900",
        "run_id": "77",
        "run_attempt": attempt,
        "head_sha": "abc123",
        "failed_steps": list(failed_steps),
        "log": log or IMAGE_PULL_LOG,
    }


class _StandInGitHub:
    """A stand-in GitHub: one armed PR with one failed required check."""

    def __init__(self, jobs: list[dict[str, object]]) -> None:
        self.jobs = jobs
        self.calls: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def main_head_sha(self) -> str:
        return "main"

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": ["tests (2)"]}

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return self.jobs

    def rerun_failed_jobs(self, *, run_id: str) -> None:
        self.calls.append(("rerun", run_id))

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))


def _armed_pass(gateway: _StandInGitHub) -> tuple[MergeService, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(armed_pr="11"),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    return service, events


def _armed_pr() -> PullRequest:
    return PullRequest(
        number="11",
        branch="devorg-t-GH-11-fix",
        author="dev-org-app[bot]",
        auto_merge_armed=True,
        updated_at="2020-01-01T00:00:00Z",
    )


def test_an_image_pull_failure_is_rerun_once_and_journalled() -> None:
    gateway = _StandInGitHub([_job()])
    service, events = _armed_pass(gateway)

    decision = service.run_once([_armed_pr()])

    assert gateway.calls == [("rerun", "77")]
    assert decision.action == "wait"
    assert service.state.armed_pr == "11"
    kinds = [kind for kind, _ in events]
    assert "merge.ci_rerun" in kinds
    payload = dict(events)["merge.ci_rerun"]
    assert payload["head_sha"] == "abc123"
    assert payload["checks"] == ["tests (2)"]


def test_a_second_setup_failure_on_the_same_head_is_not_rerun_again() -> None:
    gateway = _StandInGitHub([_job(attempt=2)])
    service, events = _armed_pass(gateway)

    service.run_once([_armed_pr()])

    assert gateway.calls == [("disarm", "11")]
    assert "merge.ci_rerun" not in [kind for kind, _ in events]


def test_a_test_failure_is_never_rerun() -> None:
    gateway = _StandInGitHub([_job(failed_steps=("Run tests",), log="FAILED tests/test_x.py::test_y")])
    service, events = _armed_pass(gateway)

    service.run_once([_armed_pr()])

    assert gateway.calls == [("disarm", "11")]
    assert "merge.ci_rerun" not in [kind for kind, _ in events]


def test_a_test_step_failure_wins_over_an_infrastructure_line_in_the_log() -> None:
    assert classify_job(_job(failed_steps=("Run tests",))) == "test"


def test_a_runner_error_with_no_failed_step_is_read_from_the_log() -> None:
    job = _job(failed_steps=(), log="The runner has received a shutdown signal.")
    assert classify_job(job) == "setup"
    assert classify_job(_job(failed_steps=(), log="exit code 1")) == "unknown"


class _CannedGitHub(GitHubCiMixin):
    """The GitHub mixin over canned API answers, recording each plain call."""

    repo = "o/r"

    def __init__(self) -> None:
        self.raw_calls: list[tuple[str, str]] = []

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        answers: dict[str, dict[str, Any]] = {
            "/repos/o/r/pulls/11": {"head": {"sha": "abc123"}},
            "/repos/o/r/actions/jobs/900": {
                "id": 900,
                "run_id": 77,
                "run_attempt": 1,
                "steps": [
                    {"name": "Set up job", "conclusion": "success"},
                    {"name": "Initialize containers", "conclusion": "failure"},
                ],
            },
        }
        if "check-runs" in path:
            return {
                "check_runs": [
                    {"id": 900, "name": "tests (2)", "conclusion": "failure"},
                    {"id": 901, "name": "lint", "conclusion": "success"},
                ]
            }
        return answers[path]

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _raw(self, method: str, path: str) -> str:
        self.raw_calls.append((method, path))
        return IMAGE_PULL_LOG if path.endswith("/logs") else ""


def test_the_github_side_reads_failed_steps_and_reruns_the_run() -> None:
    github = _CannedGitHub()

    jobs = github.failed_check_jobs(pr="11")
    github.rerun_failed_jobs(run_id="77")

    assert len(jobs) == 1
    assert jobs[0]["failed_steps"] == ["Initialize containers"]
    assert jobs[0]["run_id"] == "77"
    assert classify_job(jobs[0]) == "setup"
    assert ("POST", "/repos/o/r/actions/runs/77/rerun-failed-jobs") in github.raw_calls
