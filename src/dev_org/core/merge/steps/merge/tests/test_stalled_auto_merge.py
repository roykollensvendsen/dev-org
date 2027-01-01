"""A stalled auto-merge never holds the merge queue (issue #1217).

On 16.12 the loop armed auto-merge for PR #1214 and reported "one PR at a
time" for ten minutes while the PR stood clean with every check passed and
GitHub never merged it; two green PRs waited behind it. These tests run the
merge pass against a fake GitHub and a pinned clock: a clean, green, armed
PR is merged directly once it has stood clean for five minutes, one still
running checks is left to wait, and the next PR is taken once the stalled
one is merged.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

from dev_org.core.merge.gate.merge_pass import STALL_AFTER
from dev_org.core.merge.steps.merge import MergeDecision, MergePolicy, MergeService, MergeState, PullRequest

START = datetime(2026, 12, 16, 16, 55, tzinfo=UTC)


def _pr(number: str, *, armed: bool = False) -> PullRequest:
    """One green, own, unprotected PR the merge gates pass."""
    return PullRequest(
        number=number,
        branch=f"devorg-t-GH-{number}-fix",
        author="dev-org-app[bot]",
        required_checks=True,
        strict_up_to_date=True,
        review_present=True,
        approvals=1,
        auto_merge_armed=armed,
        updated_at="2026-12-16T16:50:00Z",
    )


class FakeGitHub:
    """Open PRs, their merge state, and the merge operations, with no network."""

    def __init__(self, prs: list[PullRequest], states: dict[str, str]) -> None:
        self.prs = {pr.number: pr for pr in prs}
        self.states = states
        self.merged: list[str] = []
        self.calls: list[tuple[str, str]] = []

    def open_prs(self) -> list[PullRequest]:
        return list(self.prs.values())

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        return {"state": self.states.get(pr, "clean"), "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.calls.append(("arm", pr))
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=True)

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))

    def rebase_pr(self, *, pr: str) -> bool:
        self.calls.append(("rebase", pr))
        return True

    def merge_pr(self, *, pr: str) -> str:
        self.calls.append(("merge", pr))
        self.merged.append(pr)
        del self.prs[pr]
        return "main-after"

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        return {"merged": True, "merge_commit": "main-after"} if pr in self.merged else None

    def main_head_sha(self) -> str:
        return "main-after" if self.merged else "main-before"


class RefusingGitHub(FakeGitHub):
    """A GitHub that refuses every direct merge."""

    def merge_pr(self, *, pr: str) -> str:
        msg = f"gh refused to merge {pr}"
        raise RuntimeError(msg)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.at = START

    def __call__(self) -> datetime:
        return self.at


def _service(github: FakeGitHub, clock: Clock, events: list[tuple[str, dict[str, object]]]) -> MergeService:
    return MergeService(
        gateway=github,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        state=MergeState(armed_pr="1214"),
        on_event=lambda kind, payload: events.append((kind, payload)),
        now=clock,
    )


def _pass(service: MergeService, github: FakeGitHub) -> MergeDecision:
    return service.run_once(github.open_prs())


def test_a_clean_green_armed_pr_is_merged_directly_after_five_minutes() -> None:
    """AC1: still open five minutes after it stood clean, the PR is merged directly."""
    github = FakeGitHub([_pr("1214", armed=True)], {"1214": "clean"})
    clock = Clock()
    events: list[tuple[str, dict[str, object]]] = []
    service = _service(github, clock, events)

    assert _pass(service, github).action == "wait"
    clock.at = START + timedelta(minutes=4)
    assert _pass(service, github).action == "wait"
    assert github.merged == []

    clock.at = START + STALL_AFTER
    decision = _pass(service, github)

    assert decision.action == "merge"
    assert decision.pr == "1214"
    assert github.merged == ["1214"]
    stalls = [payload for kind, payload in events if kind == "merge.direct_after_stall"]
    assert stalls == [{"pr": "1214", "waited_seconds": 300}]
    assert service.state.clean_since == {}


def test_an_armed_pr_still_running_checks_is_left_to_wait() -> None:
    """AC2: a PR whose checks are still running is left to wait, however long it takes.

    Since issue #1376 the green PR behind it is armed in the first pass rather
    than held back, and the waiting PR stays the one the pass tracks.
    """
    github = FakeGitHub([_pr("1214", armed=True), _pr("1215")], {"1214": "blocked"})
    clock = Clock()
    events: list[tuple[str, dict[str, object]]] = []
    service = _service(github, clock, events)

    for minutes in (0, 5, 30):
        clock.at = START + timedelta(minutes=minutes)
        decision = _pass(service, github)
        assert decision.action == ("arm" if minutes == 0 else "wait")
        assert "PR #1214 is armed and waits for its checks" in decision.reason
        assert service.state.armed_pr == "1214"

    assert github.merged == []
    assert github.calls.count(("arm", "1215")) == 1
    assert not [kind for kind, _ in events if kind == "merge.direct_after_stall"]


def test_the_clock_starts_only_when_the_pr_turns_clean() -> None:
    """AC2: time spent running checks never counts towards the five minutes."""
    github = FakeGitHub([_pr("1214", armed=True)], {"1214": "blocked"})
    clock = Clock()
    service = _service(github, clock, [])

    _pass(service, github)
    clock.at = START + timedelta(minutes=10)
    github.states["1214"] = "clean"
    assert _pass(service, github).action == "wait"
    clock.at = START + timedelta(minutes=14)
    assert _pass(service, github).action == "wait"
    clock.at = START + timedelta(minutes=15)
    assert _pass(service, github).action == "merge"


def test_the_wait_message_names_the_pr_and_what_it_waits_for() -> None:
    """Issue #4124: the wait names the PR and its checks or GitHub, never a serial queue."""
    github = FakeGitHub([_pr("1214", armed=True)], {"1214": "blocked"})
    clock = Clock()
    service = _service(github, clock, [])

    checks = _pass(service, github).reason
    github.states["1214"] = "clean"
    merging = _pass(service, github).reason

    assert "PR #1214 is armed and waits for its checks" in checks
    assert "PR #1214 is clean and waits for GitHub to merge it" in merging
    assert "one PR at a time" not in checks + merging


def test_the_next_pr_is_taken_once_the_stalled_one_is_merged() -> None:
    """AC3: after the direct merge, the next pass records the merge once and moves on.

    Since issue #1376 the PRs behind the stalled one are armed in the first
    pass; the next pass writes the one merge and tracks the next armed PR.
    """
    github = FakeGitHub([_pr("1214", armed=True), _pr("1215"), _pr("1216")], {"1214": "clean"})
    clock = Clock()
    events: list[tuple[str, dict[str, object]]] = []
    service = _service(github, clock, events)

    assert _pass(service, github).action == "arm"
    assert ("arm", "1215") in github.calls
    assert ("arm", "1216") in github.calls
    clock.at = START + STALL_AFTER
    assert _pass(service, github).action == "merge"

    _pass(service, github)

    assert service.state.armed_pr == "1215"
    assert [kind for kind, _ in events].count("pr.merged") == 1


def test_a_refused_direct_merge_keeps_waiting() -> None:
    """A direct merge GitHub refuses is reported, and the pass waits as before."""
    github = RefusingGitHub([_pr("1214", armed=True)], {"1214": "clean"})
    clock = Clock()
    service = _service(github, clock, [])

    _pass(service, github)
    clock.at = START + STALL_AFTER
    decision = _pass(service, github)

    assert decision.action == "wait"
    assert "direct merge failed" in decision.reason


def test_the_clean_clock_survives_a_restart() -> None:
    """The time a PR first stood clean is kept in the durable merge state."""
    state = MergeState(clean_since={"1214": START.isoformat()})

    assert MergeState.from_dict(state.to_dict()).clean_since == {"1214": START.isoformat()}
