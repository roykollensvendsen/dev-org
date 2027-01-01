"""A required check that was cancelled is rerun once for each head commit (issue #4597).

The merge pass counted a cancelled check as failed, while the reader of the
failed jobs left it out, so the pull request stood still. These tests drive
the merge pass through the loop's own gateway wiring and the real GitHub mixins,
with GitHub's answers canned.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.gateway.github.ci import GitHubCiMixin
from dev_org.adapters.gateway.github.pulls import GitHubPullsMixin
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, MergeStateStore, PullRequest
from dev_org.service.loop.loop_wiring.merge_gateway import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter
    from dev_org.core.merge.steps.merge import MergeDecision

_RERUN = ("POST", "/repos/o/r/actions/runs/77/rerun")


class _GitHub(GitHubCiMixin, GitHubPullsMixin):
    """One pull request on GitHub, whose checks a test sets by name."""

    repo = "o/r"

    def __init__(self, **conclusions: str) -> None:
        self.conclusions = conclusions
        self.head = "abc123"
        self.run_id = 77
        self.attempt = 1
        self.posts: list[tuple[str, str]] = []
        self.moves: list[str] = []
        self.refuses = False

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        del method, body
        if path == "/repos/o/r/pulls/11":
            return {"head": {"sha": self.head}, "mergeable_state": "blocked"}
        if "/check-runs" in path:
            runs = enumerate(self.conclusions.items())
            return {
                "check_runs": [
                    {"id": ident, "name": name, "status": "completed", "conclusion": conclusion}
                    for ident, (name, conclusion) in runs
                ]
            }
        if path.startswith("/repos/o/r/actions/jobs/"):
            job = path.rsplit("/", 1)[1]
            steps = [{"name": "Run tests", "conclusion": "failure"}]
            return {"id": job, "run_id": self.run_id, "run_attempt": self.attempt, "steps": steps}
        if path.startswith("/repos/o/r/compare/"):
            return {"behind_by": 0}  # the head holds the layer-folder move (issue #6686)
        raise AssertionError(path)

    def _required_check_names(self) -> frozenset[str]:
        return frozenset({"tests", "lint"})

    def _raw(self, method: str, path: str) -> str:
        if method == "POST":
            if self.refuses:
                msg = "HTTP Error 403: the run is still going"
                raise OSError(msg)
            self.posts.append((method, path))
        return ""

    def main_head_sha(self) -> str:
        return "main"

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.moves.append(f"arm {pr}")

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.moves.append(f"disarm {pr}")


class _Passes:
    """Merge passes over one GitHub, each by a new service, as after a restart."""

    def __init__(self, github: _GitHub, path: Path, *, armed: bool = False) -> None:
        self.github = github
        self.armed = armed
        self.store = MergeStateStore(path / "merge.json")
        self.store.save(MergeState(shadow_rounds=0, armed_pr="11" if armed else None))
        self.events: list[tuple[str, dict[str, object]]] = []

    def run(self) -> MergeDecision:
        service = MergeService(
            gateway=merge_gateway(cast("GitHubAdapter", self.github), gateway_type=GatewayService),
            policy=MergePolicy(require_branch_protection=False, required_reviews={"low": 0}),
            store=self.store,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )
        pull = PullRequest(
            number="11",
            branch="devorg/11-fix",
            author="dev-org-app[bot]",
            risk="low",
            auto_merge_armed=self.armed,
        )
        return service.run_once([pull])

    def reruns(self) -> list[dict[str, object]]:
        """What was recorded about each rerun."""
        return [payload for kind, payload in self.events if kind == "merge.ci_rerun"]


@pytest.mark.parametrize("armed", [True, False])
def test_a_cancelled_required_check_is_rerun_and_recorded(tmp_path: Path, *, armed: bool) -> None:
    github = _GitHub(tests="cancelled", lint="success")
    passes = _Passes(github, tmp_path, armed=armed)

    decision = passes.run()

    assert github.posts == [_RERUN]
    assert passes.reruns() == [
        {"pr": "11", "head_sha": "abc123", "checks": ["tests"], "runs": ["77"], "cancelled": True}
    ]
    assert decision.action == ("wait" if armed else "arm")
    assert "disarm 11" not in github.moves


@pytest.mark.parametrize("armed", [True, False])
def test_a_check_cancelled_again_is_red_and_not_rerun(tmp_path: Path, *, armed: bool) -> None:
    github = _GitHub(tests="cancelled")
    passes = _Passes(github, tmp_path, armed=armed)
    passes.run()
    github.attempt = 2

    for _ in range(2):
        decision = passes.run()
        assert decision.action == "skip"
        assert "were cancelled twice: tests" in decision.reason

    assert github.posts == [_RERUN]
    assert len(passes.reruns()) == 1


def test_a_new_run_on_the_same_head_is_not_rerun_again(tmp_path: Path) -> None:
    github = _GitHub(tests="cancelled")
    passes = _Passes(github, tmp_path)
    passes.run()
    github.run_id = 78

    assert "cancelled twice" in passes.run().reason
    assert github.posts == [_RERUN]


def test_a_rerun_github_does_not_show_yet_is_waited_for(tmp_path: Path) -> None:
    github = _GitHub(tests="cancelled")
    passes = _Passes(github, tmp_path, armed=True)

    assert [passes.run().action, passes.run().action] == ["wait", "wait"]
    assert github.posts == [_RERUN]


def test_a_new_head_gets_a_rerun_of_its_own(tmp_path: Path) -> None:
    github = _GitHub(tests="cancelled")
    passes = _Passes(github, tmp_path)
    passes.run()
    github.head = "def456"
    github.run_id = 78

    passes.run()

    assert [payload["head_sha"] for payload in passes.reruns()] == ["abc123", "def456"]


def test_a_refused_rerun_is_asked_for_again_at_the_next_pass(tmp_path: Path) -> None:
    github = _GitHub(tests="cancelled")
    github.refuses = True
    passes = _Passes(github, tmp_path)

    assert "failed: tests" in passes.run().reason
    assert passes.reruns() == []

    github.refuses = False
    passes.run()
    assert github.posts == [_RERUN]


@pytest.mark.parametrize(
    ("checks", "reason"),
    [
        pytest.param(
            {"tests": "cancelled", "lint": "failure"}, "failed: lint, tests", id="cancelled and failed"
        ),
        pytest.param({"tests": "success", "extra": "cancelled"}, "", id="cancelled but not required"),
    ],
)
def test_a_real_failure_or_an_unrequired_check_starts_no_rerun(
    checks: dict[str, str], reason: str, tmp_path: Path
) -> None:
    github = _GitHub(**checks)
    passes = _Passes(github, tmp_path)

    decision = passes.run()

    assert github.posts == []
    assert passes.reruns() == []
    assert decision.action == ("skip" if reason else "arm")
    assert reason in decision.reason
    assert "twice" not in decision.reason
