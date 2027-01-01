"""A pull request red from an older main run is updated once main is green (issue #3659).

Main was red from 08.02 to 08.16 Oslo time on 24 December: the view-time
guard failed at 808.1 s. PRs #3616, #3627 and #3631 were tested in that
window and failed with exactly main's error. An hour after main turned green
all three still sat red. Here the same day is replayed over recorded GitHub
answers: their base runs were green, the red main run came after.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.core.merge.ci.red_pr_sweep import FROM_MAIN_EVENT, RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.service.loop.loop_wiring.merge_step import branch_update_on, red_from_main_on

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter

_GUARD = "FAILED tests/test_tui_suite_time.py::test_the_view_suite_stays_fast - 808.1 s"
#: Each PR with its issue, all three on main's last green commit before it turned red.
_PRS = {"3616": "3600", "3627": "3610", "3631": "3620"}
#: Main's push runs, newest first: green again, the red run, and the PRs' green base.
_MAIN_RUNS = [
    {"id": 903, "head_sha": "green2", "conclusion": "success"},
    {"id": 902, "head_sha": "red1", "conclusion": "failure"},
    {"id": 901, "head_sha": "base0", "conclusion": "success"},
]

Events = list[tuple[str, dict[str, object]]]


class _ChristmasEveGitHub(GitHubCiMixin):
    """GitHub's answers at 08.20 on 24 December, main green again."""

    repo = "owner/repo"
    host = "api.github.com"

    def __init__(self, pr_log: str = _GUARD) -> None:
        self.pr_log = pr_log
        self.rebased: list[str] = []

    def rebase_pr(self, *, pr: str) -> bool:
        self.rebased.append(pr)
        return True

    def _api(self, method: str, path: str, *, body: Any = None) -> Any:
        del method, body  # only reads are recorded
        if path.startswith("/repos/owner/repo/actions/runs?"):
            return {"workflow_runs": self._runs(path)}
        number = path.rsplit("/", 1)[-1]
        if path.startswith("/repos/owner/repo/pulls/"):
            return {"head": {"sha": f"head{number}"}, "base": {"sha": "base0"}}
        if "/check-runs?" in path:
            return {"check_runs": [{"id": 11, "name": "test", "conclusion": "failure"}]}
        if path == "/repos/owner/repo/actions/jobs/11":
            return {"id": 11, "run_id": 5, "steps": []}
        return {"jobs": [{"id": 21, "conclusion": "failure"}]}  # the red main run's failed job

    @staticmethod
    def _runs(path: str) -> list[dict[str, object]]:
        if "head_sha=" in path:
            return [run for run in _MAIN_RUNS if f"head_sha={run['head_sha']}" in path]
        return _MAIN_RUNS

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _job_log(self, job_id: str) -> str:
        return {"11": self.pr_log, "21": _GUARD}[job_id]


def _held(tmp_path: Path) -> WaitingDrafts:
    """The register as the merge pass left it: all three held for their hand-back."""
    register = WaitingDrafts(tmp_path / "waiting.json")
    for pr, issue in _PRS.items():
        register.hold_for_handback(issue, pr)
    return register


def test_a_pr_red_from_a_main_run_after_its_base_matches_that_run() -> None:
    assert _ChristmasEveGitHub().matching_main_run(pr="3616") == "902"
    assert _ChristmasEveGitHub("FAILED tests/test_mine.py::test_own").matching_main_run(pr="3616") == ""


def test_the_three_prs_of_christmas_eve_are_updated_on_the_first_sweep(tmp_path: Path) -> None:
    github = _ChristmasEveGitHub()
    gateway = cast("GitHubAdapter", github)
    events: Events = []
    register = _held(tmp_path)
    sweep = RedPrSweep(
        lambda: [(issue, pr) for pr, issue in _PRS.items()],
        lambda name, payload: events.append((name, payload)),
        register,
        from_main=red_from_main_on(lambda: gateway),
        update=branch_update_on(lambda: gateway),
    )

    assert sweep() == []

    assert github.rebased == list(_PRS)
    assert events == [
        (FROM_MAIN_EVENT, {"issue": issue, "pr": pr, "main_run": "902"}) for pr, issue in _PRS.items()
    ]
    assert register.handback_issues() == frozenset()
