"""A CI run that failed in setting up is rerun once, a test failure never (issue #1076).

On 16.12 a required check failed because GitHub's runner could not pull the
database image from Docker Hub; the merge pass passed the PR over as red and
it waited for a person to rerun it. These tests drive the merge pass against
a stand-in GitHub that reports the failed jobs and records each rerun.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from dev_org.adapters.gateway.github import shapes
from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.core.merge.ci.ci_rerun import classify_job, hung_runs, rerun_hung_checks
from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service.loop.loop_wiring.stall_facts import with_stall_facts

if TYPE_CHECKING:
    from pathlib import Path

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


#: Issue #3203: the stall watch named PR #3183 at 03.25 UTC, its checks unfinished for 3688 seconds.
_STALLED_AT = datetime.fromisoformat("2026-12-23T03:25:18.899126+00:00")
_ARMED_AT = (_STALLED_AT - timedelta(seconds=3688)).isoformat()


class _HungGitHub:
    """A stand-in GitHub whose two required checks of PR #3183 hang unfinished."""

    def __init__(self, attempt: int = 1) -> None:
        self.restarted: list[str] = []
        self.jobs = [
            {
                "name": name,
                "run_id": run,
                "status": "in_progress",
                "run_attempt": attempt,
                "started_at": _ARMED_AT,
            }
            for name, run in (("checks (3.14)", "501"), ("commits", "502"))
        ]

    def unfinished_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        return self.jobs if pr == "3183" else []

    def restart_run(self, *, run_id: str) -> None:
        self.restarted.append(run_id)


def test_the_hung_checks_of_pr_3183_are_restarted_before_the_stall_watch_names_them() -> None:
    github = _HungGitHub()
    journal: list[tuple[str, dict[str, object]]] = []
    before_stall = _STALLED_AT - timedelta(minutes=10)

    def record(event: str, payload: dict[str, object], _message: str) -> None:
        journal.append((event, payload))

    assert rerun_hung_checks(github, pr="3183", now=before_stall, record=record)
    assert github.restarted == ["501", "502"]
    assert journal[0][1]["checks"] == ["checks (3.14)", "commits"]
    again = _HungGitHub(attempt=2)
    assert not rerun_hung_checks(again, pr="3183", now=_STALLED_AT, record=record)
    assert not hung_runs(_HungGitHub().jobs, datetime.fromisoformat(_ARMED_AT) + timedelta(minutes=5))


#: Issue #3270: the stall watch named PR #3255 at 07.01 UTC, its checks unfinished for 3603 seconds.
_STALLED_3255 = datetime.fromisoformat("2026-12-23T07:01:45.093333+00:00")


def test_the_queued_checks_of_pr_3255_are_restarted_before_the_stall_watch_names_them() -> None:
    created = (_STALLED_3255 - timedelta(seconds=3603)).isoformat()
    github = _HungGitHub()
    for job in github.jobs:
        job.update(status="queued", started_at=None, created_at=created)

    assert rerun_hung_checks(
        github, pr="3183", now=_STALLED_3255 - timedelta(minutes=10), record=lambda *_: None
    )
    assert github.restarted == ["501", "502"]


#: Issue #3525: GitHub's answer for PR #3390's head at the stall, as read back with ``gh api``.
#: The ``commits`` run concluded in ten seconds, yet its status stayed ``in_progress``.
_HEAD_3390 = "f762440a20612468af7a38ae7e9257e5264bbf43"
_STALLED_3390 = datetime.fromisoformat("2026-12-23T19:37:12.771894+00:00")
_RUNS_3390: dict[str, object] = {
    "total_count": 2,
    "check_runs": [
        {
            "id": 158839724048,
            "name": "commits",
            "status": "in_progress",
            "conclusion": "success",
            "started_at": "2026-12-23T18:27:08Z",
            "completed_at": "2026-12-23T18:27:18Z",
        },
        {
            "name": "checks (3.14)",
            "status": "completed",
            "conclusion": "failure",
            "started_at": "2026-12-23T18:30:48Z",
        },
    ],
}


class _Hub3390:
    """GitHub's reads of PR #3390 at the stall, judged by the gateway's own readers."""

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        assert pr == "3390"
        required = frozenset({"commits", "checks (3.14)"})
        return {
            "state": "blocked",
            "failed_checks": shapes.failed_checks(_RUNS_3390, required),
            "unfinished_checks": shapes.unfinished_checks(_RUNS_3390, required),
        }

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        assert sha == _HEAD_3390
        return {"commits": "success", "checks (3.14)": "failure"}


def test_the_concluded_commits_check_of_pr_3390_is_not_named_unfinished() -> None:
    snapshot = {"number": "3390", "head_sha": _HEAD_3390, "draft": False, "branch": "devorg/3390-x"}
    facts = with_stall_facts([snapshot], cast("Any", _Hub3390()))
    broken = stall_watch.broken_rules(facts, now=_STALLED_3390)

    assert facts[0]["unfinished_checks"] == []
    assert [b for b in broken if b.rule == stall_watch.CHECKS_UNFINISHED] == []
    commits = {"name": "commits", "run_id": "51406649702", "status": "in_progress", "conclusion": "success"}
    assert hung_runs([{**commits, "started_at": "2026-12-23T18:27:08Z"}], _STALLED_3390) == []


#: Issue #3544: PR #3533 conflicted with main (GitHub: ``dirty``), so none of its checks ever started.
_HEAD_3533 = "682955cf760b55d9282894627fc122f1edf08161"
_STALLED_3533 = datetime.fromisoformat("2026-12-23T21:20:05.134141+00:00")


class _Hub3533:
    """GitHub's reads of PR #3533 at the stall: in conflict, with no check run at all."""

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        assert pr == "3533"
        required = frozenset({"commits", "checks (3.14)"})
        runs: dict[str, object] = {"total_count": 0, "check_runs": []}
        return {
            "state": "dirty",
            "failed_checks": shapes.failed_checks(runs, required),
            "unfinished_checks": shapes.unfinished_checks(runs, required),
        }

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        assert sha == _HEAD_3533
        return {}


def test_the_conflicted_pr_3533_is_named_in_conflict_not_for_checks_that_cannot_start(
    tmp_path: Path,
) -> None:
    snapshot = {"number": "3533", "head_sha": _HEAD_3533, "draft": False, "branch": "devorg/3531-x"}
    facts = with_stall_facts([snapshot], cast("Any", _Hub3533()))
    journal: list[tuple[str, dict[str, object]]] = []
    state = tmp_path / "stalls.json"
    for minutes in (61, 0):
        now = _STALLED_3533 - timedelta(minutes=minutes)
        broken = stall_watch.broken_rules(facts, now=now)
        stall_watch.tend(broken, now, "merge pass", lambda e, p: journal.append((e, p)), state)

    assert facts[0]["unfinished_checks"] == ["checks (3.14)", "commits"]
    assert [b.rule for b in broken] == [stall_watch.CONFLICT_LEFT]
    assert all(payload["rule"] != stall_watch.CHECKS_UNFINISHED for _, payload in journal)
