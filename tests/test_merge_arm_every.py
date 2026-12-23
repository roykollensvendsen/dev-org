"""The arming pass leaves each pull request alone for one reason, in order (issue #2539).

One pass sees one pull request for each reason to leave it alone and one that
should be armed. Only that one is armed, and each of the others gives the same
reason in the pass's message as before the reasons were split into steps.
"""

from __future__ import annotations

import pathlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.merge import MergeDecision, MergeState, MergeStatus, PullRequest
from dev_org.core.merge.arm_every import ArmEvery, no_candidate_reason
from dev_org.core.merge.review_ask import mark_awaited
from dev_org.core.quality import measure as quality
from dev_org.core.stall import merge_side, watch

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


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
    source = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
    report = quality.measure(source, adapter=PythonAdapter())
    merge = next(module for module in report["modules"] if module["module"] == "core.merge")
    over = [entry["function"] for entry in merge["complex"]["over_10"]]
    assert not [name for name in over if name.startswith("core/merge/arm_every.py")]


def test_the_pass_message_is_unchanged() -> None:
    _, decision = _run()
    assert decision.reason == (
        "PR #6 in flight; armed auto-merge for PR #10: green; passed over #2 (draft); "
        "#3 (required checks red); #4 (protected class waits for the operator); "
        "#5 (held by needs:human); #7 (it has a rebase conflict); "
        "#8 (required check(s) failed: tests); #9 not updated, handed to the engine"
    )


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
    assert (watch.GREEN_NOT_ARMED, "PR #3374") not in _stalled_rules(tmp_path, accepts=True)


def test_a_review_wait_nobody_was_told_of_is_still_named(tmp_path: pathlib.Path) -> None:
    """When the label could not go on, nobody knows the PR waits, so the rule keeps its bite."""
    assert (watch.GREEN_NOT_ARMED, "PR #3374") in _stalled_rules(tmp_path, accepts=False)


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
