"""The arming pass leaves each pull request alone for one reason, in order (issue #2539).

One pass sees one pull request for each reason to leave it alone and one that
should be armed. Only that one is armed, and each of the others gives the same
reason in the pass's message as before the reasons were split into steps.
"""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.merge import MergeDecision, MergeState, MergeStatus, PullRequest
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
