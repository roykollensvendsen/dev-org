"""The arming pass leaves each pull request alone for one reason, in order (issue #2539).

One pass sees one pull request for each reason to leave it alone and one that
should be armed. Only that one is armed, and each of the others gives the same
reason in the pass's message as before the reasons were split into steps.
"""

from __future__ import annotations

import dataclasses
import pathlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.flow.diagnosis import diagnose
from dev_org.core.merge import (
    MergeDecision,
    MergePolicy,
    MergeService,
    MergeState,
    MergeStatus,
    PullRequest,
)
from dev_org.core.merge.arm_every import ArmEvery, no_candidate_reason
from dev_org.core.quality import measure as quality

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


#: Issue #3365: the merge passes on 23 December that named PR #3332, in UTC.
RECORDED = (
    "2026-12-23T10:08:40.606334+00:00",
    "2026-12-23T10:27:11.573111+00:00",
    "2026-12-23T10:32:27.522477+00:00",
    "2026-12-23T10:37:03.680542+00:00",
    "2026-12-23T10:44:28.369648+00:00",
    "2026-12-23T10:58:17.370562+00:00",
    "2026-12-23T11:06:23.504550+00:00",
    "2026-12-23T11:15:30.377808+00:00",
)
WINDOW_START = datetime(2026, 12, 23, 9, 20, 17, tzinfo=UTC)
WINDOW_END = datetime(2026, 12, 23, 11, 20, 17, tzinfo=UTC)


class _GitHub:
    """PR #3332 as GitHub held it, with its required check failed until a new run passes."""

    def __init__(self) -> None:
        self.failed = ["checks (3.14)"]
        self.pr = PullRequest(
            number="3332",
            branch="devorg/3314-lesson-stall-rule-green-draft",
            author="dev-org-app[bot]",
            required_checks=True,
            review_present=True,
            approvals=1,
        )

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        assert pr == self.pr.number
        return {"state": "blocked" if self.failed else "clean", "failed_checks": self.failed}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        """Turn auto-merge on; GitHub then merges the pull request, as its checks are green."""
        del actor, context
        assert pr == self.pr.number
        assert not self.failed
        self.pr = dataclasses.replace(self.pr, auto_merge_armed=True)

    def main_head_sha(self) -> str:
        return "main"


def test_the_recorded_passes_name_a_red_pull_request_and_the_next_one_merges_it_green() -> None:
    """PR #3332 was red in every recorded pass, not green; the first pass that sees it green arms it."""
    github = _GitHub()
    service = MergeService(
        gateway=github,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
    )
    records = [
        {
            "event_type": "loop.merge",
            "occurred_at": at,
            "payload": {"pass": service.run_once([github.pr]).reason},
        }
        for at in RECORDED
    ]
    assert not github.pr.auto_merge_armed
    kinds = {f.kind for f in diagnose(records, since=WINDOW_START, until=WINDOW_END).findings}
    assert "merge-red-past-limit" in kinds
    assert "merge-ready-passed-over" not in kinds

    github.failed = []  # the new check run passed
    decision = service.run_once([github.pr])

    assert decision.armed
    assert decision.pr == "3332"
    assert github.pr.auto_merge_armed
