"""The arming pass leaves each pull request alone for one reason, in order (issue #2539).

One pass sees one pull request for each reason to leave it alone and one that
should be armed. Only that one is armed, and each of the others gives the same
reason in the pass's message as before the reasons were split into steps.
"""

from __future__ import annotations

import json
import pathlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.merge.gate import merge_pass as likeness_pass
from dev_org.core.merge.steps.merge import (
    MergeDecision,
    MergeGateway,
    MergePolicy,
    MergeService,
    MergeState,
    MergeStatus,
    PullRequest,
)
from dev_org.core.merge.steps.merge.arm_every import ArmEvery, no_candidate_reason
from dev_org.core.merge.steps.merge.conflict_give_up import returns_on_head
from dev_org.core.merge.steps.merge.review_ask import mark_awaited
from dev_org.core.observe.flow.flow import merge_stalls as merge_side
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.watch.stall import watch
from dev_org.core.observe.watch.stall_memory import GREEN_NOT_ARMED
from dev_org.model.contracts.adapter_contracts.gateway import (
    BehindMainRefusedError,
    ClosedRefusedError,
    DraftRefusedError,
    RebaseRefusedError,
)
from dev_org.model.results.sent_back import NOT_REBASABLE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


def _refused(reason: str) -> MergeDecision:
    return MergeDecision(action="wait", reason=reason)


GREEN = MergeDecision(action="arm", reason="green")

#: One row per pull request: its number, its gate decision, GitHub's merge state,
#: whether a branch update succeeds, and the text the pass's message names it with
#: (empty when the pass is silent about it).
TABLE: list[tuple[str, MergeDecision, MergeStatus, bool, str]] = [
    ("1", GREEN, MergeStatus(state="clean"), True, ""),  # disarmed as stuck before the pass
    ("2", _refused("draft"), MergeStatus(), True, "#2 (draft)"),
    ("3", _refused("required checks red"), MergeStatus(), True, "#3 (required checks red)"),
    ("4", _refused("protected class waits for the operator"), MergeStatus(), True, "#4 (protected"),
    ("5", _refused("held by needs:human"), MergeStatus(), True, "#5 (held by needs:human)"),
    ("6", _refused("auto-merge already armed"), MergeStatus(), True, ""),  # the PR in flight
    ("7", GREEN, MergeStatus(state="dirty"), True, "#7 (it has a rebase conflict)"),
    ("8", GREEN, MergeStatus(failed_checks=("tests",)), True, "#8 (required check(s) failed: tests)"),
    ("9", GREEN, MergeStatus(state="behind"), False, "#9 not updated, handed to the engine"),
    ("10", GREEN, MergeStatus(state="behind"), True, "armed auto-merge for PR #10: green"),
]
STUCK = {"1"}
IN_FLIGHT = MergeDecision(action="arm", reason="PR #6 in flight", pr="6")


class _Pass(ArmEvery):
    """The arming step with the merge service's helpers replaced by the table."""

    def __init__(self) -> None:
        self.state = MergeState(shadow_rounds=0)
        self.gateway = object()
        self.armed: list[str] = []
        self.rows = {row[0]: row for row in TABLE}

    def run_pass(self) -> MergeDecision:
        decisions = [(PullRequest(number=number), decision) for number, decision, *_ in TABLE]
        return self._arm_every(decisions, (IN_FLIGHT, set(STUCK), False), "abc123")

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        return self.rows[pr.number][2]

    def _rebase(self, pr: PullRequest) -> bool:
        return self.rows[pr.number][3]

    def _place_refused(self, pr: PullRequest) -> str:
        del pr
        return "the engine"

    def _record(self, event_type: str, payload: dict[str, object], message: str) -> None:
        del event_type, payload, message

    def _merge_rule(self, pr: PullRequest) -> str:
        del pr
        return "squash"

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        del context
        self.armed.append(pr.number)

    def _shadow_round(self, pr: PullRequest, decision: MergeDecision) -> MergeDecision:
        del pr
        return decision

    def _no_candidate(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        stuck: set[str],
        passed_over: list[str],
        refused: Mapping[str, str],
    ) -> MergeDecision:
        del stuck
        return MergeDecision(action="wait", reason=no_candidate_reason(decisions, passed_over, refused))


def _run() -> tuple[_Pass, MergeDecision]:
    arming = _Pass()
    return arming, arming.run_pass()


def test_the_pass_names_the_pr_whose_update_main_refused() -> None:
    """The stall watch reads which PR waits for a rebase from the answer, not its prose (issue #4562)."""
    _, decision = _run()
    assert decision.refused_prs == ("9",)


def test_only_the_pull_request_that_clears_every_reason_is_armed() -> None:
    arming, decision = _run()
    assert arming.armed == ["10"]
    assert decision.armed
    assert decision.pr == "10"


@pytest.mark.parametrize(("number", "named"), [(row[0], row[4]) for row in TABLE])
def test_each_pull_request_is_named_with_its_reason(number: str, named: str) -> None:
    _, decision = _run()
    if named:
        assert named in decision.reason
    else:
        assert f"#{number} (" not in decision.reason


def test_no_arming_function_is_over_complexity_ten() -> None:
    source = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"
    report = quality.measure(source, adapter=PythonAdapter())
    merge = next(module for module in report["modules"] if module["module"] == "core.merge.steps.merge")
    over = [entry["function"] for entry in merge["complex"]["over_10"]]
    assert not [name for name in over if name.startswith("core/merge/steps/merge/arm_every.py")]


def test_the_pass_message_is_unchanged() -> None:
    _, decision = _run()
    assert decision.reason == (
        "PR #6 in flight; armed auto-merge for PR #10: green; passed over #2 (draft); "
        "#3 (required checks red); #4 (protected class waits for the operator); "
        "#5 (held by needs:human); #7 (it has a rebase conflict); "
        "#8 (required check(s) failed: tests); #9 not updated, handed to the engine"
    )


class _HandOff:
    """A gateway double that takes a pull request back to its engine and keeps the note."""

    def __init__(self) -> None:
        self.returned: list[tuple[str, tuple[object, ...]]] = []

    def resolve_conflict(self, *, pr: str) -> bool:
        message = f"PR #{pr} has no conflict as a whole to resolve"
        raise AssertionError(message)

    def conflict_hunks(self, *, pr: str) -> list[object]:
        del pr
        return []

    def return_to_engine(self, *, pr: str, hunks: Sequence[object]) -> bool:
        self.returned.append((pr, tuple(hunks)))
        return True


class _UnrebasablePass(_Pass):
    """Two green, clean pull requests; GitHub cannot rebase the first (PR #4625)."""

    def __init__(self) -> None:
        super().__init__()
        self.gateway = _HandOff()

    def run_pass(self) -> MergeDecision:
        prs = [PullRequest(number="4625", head_sha="h4625"), PullRequest(number="4626", head_sha="h4626")]
        decisions = [(prs[0], GREEN), (prs[1], GREEN)]
        return self._arm_every(decisions, (None, set(), False), "abc123")

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return MergeStatus(state="clean")

    def _place_refused(self, pr: PullRequest) -> str:
        message = f"PR #{pr.number} was not refused an update"
        raise AssertionError(message)

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        if pr.number == "4625":
            refusal = "GraphQL: This branch can't be rebased (mergePullRequest)"
            raise RebaseRefusedError(refusal)
        super()._arm(pr, context)


def test_a_pr_github_cannot_rebase_goes_back_to_its_engine_and_the_next_is_armed() -> None:
    arming = _UnrebasablePass()
    decision = arming.run_pass()
    assert arming.armed == ["4626"]
    assert "#4625 not updated, handed to its engine" in decision.reason
    assert returns_on_head(arming.state.conflict_returns, PullRequest(number="4625", head_sha="h4625")) == 1
    assert arming.gateway.returned == [("4625", (NOT_REBASABLE,))]
    assert "rebase the branch onto main commit by commit" in NOT_REBASABLE.lower()


class _DraftedPass(_Pass):
    """Two green pull requests read before another pass drafted the first (PR #4858)."""

    def run_pass(self) -> MergeDecision:
        prs = [PullRequest(number="4858", head_sha="h4858"), PullRequest(number="4859", head_sha="h4859")]
        return self._arm_every([(prs[0], GREEN), (prs[1], GREEN)], (None, set(), False), "abc123")

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return MergeStatus(state="clean")

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        if pr.number == "4858":
            refusal = "GraphQL: Pull request Pull request is a draft (enablePullRequestAutoMerge)"
            raise DraftRefusedError(refusal)
        super()._arm(pr, context)


def test_a_pr_drafted_since_the_read_is_passed_over_and_the_next_is_armed() -> None:
    arming = _DraftedPass()
    decision = arming.run_pass()
    assert arming.armed == ["4859"]
    assert "#4858 (a draft since the pass read it)" in decision.reason
    assert "4858" not in decision.refused_prs


class _ClosedPass(_DraftedPass):
    """Two green pull requests read before a delivery closed the first (PR #4997)."""

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        if pr.number == "4858":
            refusal = "GraphQL: Pull request Pull request is closed (enablePullRequestAutoMerge)"
            raise ClosedRefusedError(refusal)
        super(_DraftedPass, self)._arm(pr, context)


def test_a_pr_closed_since_the_read_is_passed_over_and_the_next_is_armed() -> None:
    arming = _ClosedPass()
    decision = arming.run_pass()
    assert arming.armed == ["4859"]
    assert "#4858 (closed since the pass read it)" in decision.reason
    assert "4858" not in decision.refused_prs


class _BehindMainPass(_DraftedPass):
    """Two green pull requests; GitHub calls the first clean yet refuses it as behind main (PR #6665)."""

    def __init__(self, *, updates: bool = True) -> None:
        super().__init__()
        self.updates = updates
        self.updated: list[str] = []

    def _rebase(self, pr: PullRequest) -> bool:
        self.updated.append(pr.number)
        return self.updates

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        if pr.number == "4858":
            refusal = "GraphQL: Base branch was modified. Review and try the merge again. (mergePullRequest)"
            raise BehindMainRefusedError(refusal)
        super(_DraftedPass, self)._arm(pr, context)


def test_a_pr_refused_as_behind_main_is_updated_passed_over_and_the_next_is_armed() -> None:
    """A refusal for a moved main no longer ends the pass as ``loop.merge_failed`` (issue #6688)."""
    arming = _BehindMainPass()
    decision = arming.run_pass()
    assert arming.updated == ["4858"]
    assert arming.armed == ["4859"]
    assert "#4858 (behind main; branch updated)" in decision.reason
    assert "4858" not in decision.refused_prs


def test_a_pr_behind_main_whose_update_is_refused_is_still_passed_over() -> None:
    """A refused branch update is named, and the next PR is armed all the same (issue #6688)."""
    arming = _BehindMainPass(updates=False)
    decision = arming.run_pass()
    assert arming.armed == ["4859"]
    assert "#4858 (behind main; branch update refused)" in decision.reason


#: The merge pass's reason for PR #3374 in the trace of 23 Dec (issue #3400).
NO_REVIEW = "risk class high requires 1 review(s), and no review exists"
#: PR #3374's head commit in the trace, where the owner let its hold go.
HEAD = "836415c65b4b"
#: When the green-not-armed stall was named, and how long it had been broken by then.
STALLED_AT = datetime(2026, 12, 23, 12, 23, 49, tzinfo=UTC)
BROKEN_SINCE = STALLED_AT - timedelta(seconds=1154)


class _Labels:
    """A stand-in GitHub that puts a label on when asked, or refuses it."""

    def __init__(self, *, accepts: bool) -> None:
        self.accepts = accepts

    def add_issue_label(self, number: str, label: str) -> None:
        del number, label
        if not self.accepts:
            message = "refused"
            raise RuntimeError(message)


class _ReviewPass(_Pass):
    """Passes over only PR #3374, green on GitHub but refused for a missing review."""

    def run_review_pass(self) -> MergeDecision:
        pr = PullRequest(number="3374", head_sha=HEAD, branch="devorg/3360-ci", risk="high")
        decision = MergeDecision(action="skip", reason=NO_REVIEW, pr="3374", needs_review=True)
        return self._arm_every([(pr, decision)], (None, set(), False), "abc123")

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return MergeStatus(state="clean")


def _stalled_rules(tmp_path: pathlib.Path, *, accepts: bool) -> list[tuple[object, object]]:
    """Replay the trace's passes from when PR #3374 broke the rule until it was named; the stalls named."""
    arming = _ReviewPass()
    arming.gateway = _Labels(accepts=accepts)
    snapshot = {"number": "3374", "head_sha": HEAD, "branch": "devorg/3360-ci", "checks": "SUCCESS"}
    named: list[tuple[object, object]] = []

    def record(event: str, payload: dict[str, object]) -> None:
        del event
        named.append((payload["rule"], payload["subject"]))

    for instant in (BROKEN_SINCE, BROKEN_SINCE + timedelta(minutes=3), STALLED_AT):
        # the gate refuses for the review, not for needs:human: the owner took the label off
        arming.run_review_pass()
        snapshots = mark_awaited([snapshot], arming.state.review_asked)
        watch.tend(watch.broken_rules(snapshots, now=instant), instant, NO_REVIEW, record, tmp_path / "s")
    return named


def test_the_replayed_trace_no_longer_names_a_pr_the_owner_was_told_waits_for_a_review(
    tmp_path: pathlib.Path,
) -> None:
    """PR #3374 was labelled and its owner let the label go, so the wait is known (issue #3400)."""
    assert (GREEN_NOT_ARMED, "PR #3374") not in _stalled_rules(tmp_path, accepts=True)


def test_a_review_wait_nobody_was_told_of_is_still_named(tmp_path: pathlib.Path) -> None:
    """When the label could not go on, nobody knows the PR waits, so the rule keeps its bite."""
    assert (GREEN_NOT_ARMED, "PR #3374") in _stalled_rules(tmp_path, accepts=False)


#: The merge passes of 23 Dec that the lesson of issue #3365 names, as recorded.
EVIDENCE = [
    "2026-12-23T10:08:40.606334+00:00",
    "2026-12-23T10:27:11.573111+00:00",
    "2026-12-23T10:32:27.522477+00:00",
    "2026-12-23T10:37:03.680542+00:00",
    "2026-12-23T10:44:28.369648+00:00",
    "2026-12-23T10:58:17.370562+00:00",
    "2026-12-23T11:06:23.504550+00:00",
    "2026-12-23T11:15:30.377808+00:00",
]
LESSON_UNTIL = datetime(2026, 12, 23, 11, 20, 17, tzinfo=UTC)


def _replayed() -> tuple[list[str], list[merge_side.MergeStall]]:
    """Run one real pass per evidence record; what was armed, and the stalls read from the messages."""
    armed: list[str] = []
    records = []
    for at in EVIDENCE:
        arming, decision = _run()
        armed += arming.armed
        records.append({"event_type": "loop.merge", "occurred_at": at, "payload": {"pass": decision.reason}})
    stalls = merge_side.merge_stalls(
        records, until=LESSON_UNTIL, moment=lambda r: datetime.fromisoformat(str(r["occurred_at"]))
    )
    return armed, stalls


def test_the_replayed_passes_merge_the_green_pr_and_read_the_red_one_as_red() -> None:
    """Issue #3365: a reason cut at ``check(s`` read a red PR as green and passed over."""
    armed, stalls = _replayed()
    assert armed == ["10"] * len(EVIDENCE)  # the green, ready PR is armed on every pass
    by_kind = {(stall.kind, stall.subjects): stall for stall in stalls}
    assert ("merge-ready-passed-over", ("PR #8",)) not in by_kind
    red = by_kind[("merge-red-past-limit", ("PR #8",))]
    assert red.evidence["reason"] == "required check(s) failed: tests"


class _TurnsGreen(_Pass):
    """One PR, PR #3332, whose failed required check passes between two passes."""

    def __init__(self) -> None:
        super().__init__()
        self.status = MergeStatus(state="clean", failed_checks=("tests",))

    def one_pass(self) -> MergeDecision:
        return self._arm_every([(PullRequest(number="3332"), GREEN)], (None, set(), False), "abc123")

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return self.status


def test_a_pr_whose_checks_turn_green_is_armed_on_the_next_pass() -> None:
    """Issue #3365: once its checks pass, a ready PR is armed on the very next pass, not later."""
    arming = _TurnsGreen()
    red = arming.one_pass()
    assert arming.armed == []
    assert "#3332 (required check(s) failed: tests)" in red.reason
    arming.status = MergeStatus(state="clean")
    green = arming.one_pass()
    assert arming.armed == ["3332"]
    assert green.armed_prs == ("3332",)


#: The evidence record on whose pass PR #3332's failed check is taken to have passed.
TURNS_GREEN_AT = 6


def _replay_pr_3332() -> tuple[list[int], list[merge_side.MergeStall]]:
    """The evidence passes run on PR #3332, red until ``TURNS_GREEN_AT``: the passes arming it, the stalls."""
    arming = _TurnsGreen()
    armed_on: list[int] = []
    records = []
    for index, at in enumerate(EVIDENCE):
        if index == TURNS_GREEN_AT:
            arming.status = MergeStatus(state="clean")
        before = len(arming.armed)
        decision = arming.one_pass()
        armed_on += [index] * (len(arming.armed) - before)
        records.append({"event_type": "loop.merge", "occurred_at": at, "payload": {"pass": decision.reason}})
    stalls = merge_side.merge_stalls(
        records, until=LESSON_UNTIL, moment=lambda r: datetime.fromisoformat(str(r["occurred_at"]))
    )
    return armed_on, stalls


def test_pr_3332_replayed_on_the_evidence_is_armed_on_the_pass_its_checks_turn_green() -> None:
    """Issue #3365: on the lesson's eight passes, PR #3332 is armed once green, never read as passed over."""
    armed_on, stalls = _replay_pr_3332()
    assert armed_on[0] == TURNS_GREEN_AT  # the stand-in never merges, so later passes arm it again
    kinds = {(stall.kind, stall.subjects) for stall in stalls}
    assert ("merge-ready-passed-over", ("PR #3332",)) not in kinds
    assert ("merge-red-past-limit", ("PR #3332",)) in kinds


#: The pass of 24 Dec 20.19 UTC: the PRs it armed, in order, and the one it named (issue #3901).
ARMED_AT_2019 = ["3899", "3898", "3897", "3896", "3894"]
NAMED_AT = datetime(2026, 12, 24, 20, 19, 14, 424878, tzinfo=UTC)
GREEN_SINCE = NAMED_AT - timedelta(seconds=1168)
LOW_RISK = MergeDecision(
    action="arm", reason="risk low, required reviews satisfied, no blocking review finding"
)


class _TracePass(_Pass):
    """The 20.19 pass: every green, low-risk PR clears the gates and is armed."""

    def run_trace_pass(self) -> MergeDecision:
        decisions = [(PullRequest(number=number), LOW_RISK) for number in ARMED_AT_2019]
        return self._arm_every(decisions, (None, set(), False), "abc123")

    def _merge_status(self, pr: PullRequest) -> MergeStatus:
        del pr
        return MergeStatus(state="clean")

    def _rebase(self, pr: PullRequest) -> bool:
        del pr
        return True


def _own_folders(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the watch's and the likeness hold's memories in the test's own folder."""
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(likeness_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")


def _replay_trace(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], list[object]]:
    """Two watched passes: one that armed nothing when PR #3894 turned green, then the 20.19 pass."""
    _own_folders(tmp_path, monkeypatch)
    snapshots = [
        {"number": n, "head_sha": f"h{n}", "branch": f"devorg/{n}-x", "checks": "SUCCESS"}
        for n in ARMED_AT_2019
    ]
    arming = _TracePass()
    named: list[object] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append(payload["subject"])

    def released(_snaps: object) -> MergeDecision:
        return MergeDecision(action="release", reason="released stale partial PR #3883", pr="3883")

    def armed(_snaps: object) -> MergeDecision:
        return arming.run_trace_pass()

    watch.watched_pass(snapshots, object(), released, record, watch.LiveFacts(now=GREEN_SINCE))
    watch.watched_pass(snapshots, object(), armed, record, watch.LiveFacts(now=NAMED_AT))
    return arming.armed, named


def test_the_replayed_trace_no_longer_names_a_pr_its_own_pass_just_armed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3901: the 20.19 pass armed PR #3894, and the watch named it green and not armed."""
    armed, named = _replay_trace(tmp_path, monkeypatch)
    assert armed == ARMED_AT_2019
    assert "PR #3894" not in named
    assert named == []


def test_a_green_pr_no_pass_arms_is_still_named(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rule keeps its bite: a green PR left unarmed past its limit is still named."""
    _own_folders(tmp_path, monkeypatch)
    snapshot = {"number": "3894", "head_sha": "h", "branch": "devorg/3826-x", "checks": "SUCCESS"}
    named: list[object] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append(payload["subject"])

    def nothing(_snaps: object) -> MergeDecision:
        return MergeDecision(action="wait", reason="no mergeable PR")

    for instant in (GREEN_SINCE, NAMED_AT):
        watch.watched_pass([snapshot], object(), nothing, record, watch.LiveFacts(now=instant))
    assert named == ["PR #3894"]


#: The trace excerpt of issue #4553, as the stall watch wrote it (reason shortened).
EXCERPT = json.loads(
    '{"event_type": "flow.stalled", "occurred_at": "2026-12-26T00:40:17.250553+00:00",'
    ' "payload": {"rule": "green-not-armed", "subject": "PR #4539", "age_seconds": 870,'
    ' "reason": "released stale partial PR #4542 for issue #3805"}}'
)
#: The instant of the excerpt, and when PR #4539 turned green: both read from the excerpt itself.
EXCERPT_AT = datetime.fromisoformat(EXCERPT["occurred_at"])
GREEN_AT = EXCERPT_AT - timedelta(seconds=EXCERPT["payload"]["age_seconds"])
#: The two passes of 26 Dec that each released a stale partial draft, and the
#: draft each released; the second named PR #4539 green and not armed (issue #4553).
RELEASE_PASSES = [(GREEN_AT, "4534"), (EXCERPT_AT, "4542")]
GREEN_PRS = ("4539", "4535")


def _snapshot(number: str, **extra: object) -> dict[str, object]:
    """One own PR as the pass reads it: green, reviewed, its checks passed."""
    base: dict[str, object] = {
        "number": number,
        "branch": f"devorg/{number}-x",
        "head_sha": f"h{number}",
        "author": "dev-org-app[bot]",
        "checks": "SUCCESS",
        "required_checks": True,
        "review_present": True,
        "approvals": 1,
    }
    return {**base, **extra}


def _stale_partial(number: str) -> dict[str, object]:
    """A partial draft whose last commit is two days old, so the pass releases it."""
    return _snapshot(number, draft=True, partial=True, checks="", updated_at="2026-12-24T00:00:00Z")


class _ReleasingGitHub:
    """A GitHub that tags and closes a partial draft, and arms what it is asked to."""

    def __init__(self) -> None:
        self.armed: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return []

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str | None) -> str:
        del branch, head_sha
        return f"partial/{issue}/{pr}"

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.armed.append(pr)

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "clean", "failed_checks": []}

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def main_head_sha(self) -> str:
        return "main-1"


def _clock(at: datetime) -> Callable[[], datetime]:
    """A clock that always reads ``at``, the instant of the pass being replayed."""
    return lambda: at


def _replay_release_passes(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[str], list[str]]:
    """Replay the two releasing passes on the real merge service; what was armed, and the stalls named."""
    _own_folders(tmp_path, monkeypatch)
    github = _ReleasingGitHub()
    state = MergeState(shadow_rounds=0, last_main_sha="main-1")
    named: list[str] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append(f"{payload['rule']} {payload['subject']}")

    for instant, draft in RELEASE_PASSES:
        service = MergeService(
            gateway=cast("MergeGateway", github),
            policy=MergePolicy(require_branch_protection=False),
            state=state,
            now=_clock(instant),
        )
        snapshots = [
            _stale_partial(draft),
            *(_snapshot(n, auto_merge_armed=n in github.armed) for n in GREEN_PRS),
        ]
        watch.watched_pass(snapshots, object(), service.run_once, record, watch.LiveFacts(now=instant))
    return github.armed, named


def test_the_replayed_release_passes_arm_the_green_prs_and_name_none(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4553: a pass that released a stale draft armed nothing, so PR #4539 stood unarmed."""
    armed, named = _replay_release_passes(tmp_path, monkeypatch)
    assert armed[:2] == list(GREEN_PRS)  # the first releasing pass arms both green PRs
    assert f"{GREEN_NOT_ARMED} PR #4539" not in named
    assert named == []


def _release_only(_snaps: object) -> MergeDecision:
    """The pass before the fix: it released the draft and armed nothing."""
    reason = "released stale partial PR #4542 for issue #3805"
    return MergeDecision(action="release", reason=reason, pr="4542")


def _replay_excerpt(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, *, fixed: bool
) -> tuple[list[str], list[str], str]:
    """PR #4539 green and unarmed since ``GREEN_AT``; then the excerpt's pass, which releases PR #4542."""
    _own_folders(tmp_path, monkeypatch)
    github = _ReleasingGitHub()
    named: list[str] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append(f"{payload['rule']} {payload['subject']}")

    green = _snapshot("4539")
    watch.watched_pass([green], object(), _release_only, record, watch.LiveFacts(now=GREEN_AT))
    service = MergeService(
        gateway=cast("MergeGateway", github),
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0, last_main_sha="main-1"),
        now=_clock(EXCERPT_AT),
    )
    run_once = service.run_once if fixed else _release_only
    snapshots = [{**_stale_partial("4542"), "branch": "devorg/3805-x"}, green]  # the excerpt's issue
    reason = watch.watched_pass(snapshots, object(), run_once, record, watch.LiveFacts(now=EXCERPT_AT))
    return github.armed, named, reason


def test_the_trace_excerpt_pass_arms_pr_4539_and_relieves_green_not_armed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4553: at the excerpt's instant, the pass that releases PR #4542 now arms PR #4539 too."""
    armed, named, reason = _replay_excerpt(tmp_path, monkeypatch, fixed=True)
    stalled = EXCERPT["payload"]
    assert stalled["rule"] == GREEN_NOT_ARMED
    assert armed == ["4539"]
    assert reason.startswith(stalled["reason"])
    assert "armed auto-merge for PR #4539" in reason
    assert f"{stalled['rule']} {stalled['subject']}" not in named


def test_the_trace_excerpt_pass_that_only_releases_still_names_pr_4539(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The replay has bite: a releasing pass that arms nothing is named exactly as the trace was."""
    armed, named, _reason = _replay_excerpt(tmp_path, monkeypatch, fixed=False)
    assert armed == []
    assert f"{GREEN_NOT_ARMED} PR #4539" in named
