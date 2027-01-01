"""A delivery that passed its checks is never called failed (issue #4675).

On 25.12 and 26.12, 72 drafts opened with the reason ``failed`` named no
failing test: their local checks had passed, or were skipped as late, and only
a criterion without a named test made them fail. PR #4628 passed locally and
PR #4645 skipped its checks as late. Both are replayed here: each is opened as
``criteria unproven``, turns ready on a green CI, and is never released as stale
while CI on its head is green or still running.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from dev_org.core.delivery.steps.delivery import late_checks
from dev_org.core.delivery.steps.delivery.attempt import _a_check_failed
from dev_org.core.merge.drafts import draft_body, ready_on_ci, ready_on_ci_round
from dev_org.core.merge.drafts.ready_on_ci_round import UNPROVEN_WAITS
from dev_org.core.merge.steps.merge import MergeService, MergeState
from dev_org.core.merge.steps.merge.model import PullRequest
from dev_org.model.board.lifecycle import CriterionEvidence, attempt_outcome

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

#: The local check run of PR #4628: every check passed.
PASSED_4628 = {"results": [{"command": "dev-org check", "passed": True, "tail": ["612 passed"]}]}
#: The local check run of PR #4645: the late delivery skipped its checks for CI.
SKIPPED_4645 = {"results": [{"command": "dev-org check", "passed": False, "skipped": True, "tail": []}]}

_BODY = "Status: criteria not checked.\n\n## Intent\n\nA change.\n\n## Acceptance criteria\n\n- [ ] 1. x\n"


class FakeGitHub:
    """Edits bodies, answers CI's checks on one head, and turns drafts ready."""

    def __init__(self, checks: dict[str, str]) -> None:
        self.checks = checks
        self.bodies: dict[str, str] = {}
        self.ready: list[str] = []

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return self.checks

    def pr_head(self, *, pr: str) -> dict[str, object]:
        return {"state": "open", "merged": False, "head": "abc", "body": self.bodies.get(pr, "")}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        self.ready.append(pr)

    def release_partial_pr(self, **kwargs: object) -> str:
        del kwargs
        return "tag"


def _open_draft(github: FakeGitHub, pr: str, verification: dict[str, Any]) -> str:
    """End a delivery whose criterion 2 names no test, the way PR ``pr`` ended; return its reason."""
    evidence = (
        CriterionEvidence(n=1, text="works", evidence="Checked: `tests/test_a.py::test_works` passed."),
        CriterionEvidence(n=2, text="reads well", evidence="Not checked: no test is named."),
    )
    outcome = attempt_outcome(evidence=evidence, checks_failed=False)
    criteria = {"1": "tests/test_a.py::test_works"}
    facts = draft_body.kept_facts(verification, outcome, criteria, ["src/a.py"], (pr, "abc", f"GH-{pr}"))
    draft_body.refresh(github, pr=pr, body=_BODY, draft=True)
    return str(facts["draft_reason"])


@pytest.mark.parametrize(("pr", "verification"), [("4628", PASSED_4628), ("4645", SKIPPED_4645)])
def test_a_passing_delivery_with_an_unproven_criterion_is_criteria_unproven(
    pr: str, verification: dict[str, Any]
) -> None:
    """AC1, AC3: PR #4628 and PR #4645 open as ``criteria unproven`` and turn ready on a green CI."""
    github = FakeGitHub({"tests": "success"})
    assert _open_draft(github, pr, verification) == ready_on_ci.CRITERIA_UNPROVEN
    assert github.bodies[pr].startswith("Status: criteria unproven.")
    assert "criteria 2;" in github.bodies[pr]
    outcomes = ready_on_ci_round.look_round(github, lambda _name, _payload: None)
    assert outcomes[pr] == ready_on_ci.READY
    assert github.ready == [pr]
    assert "- [x] 2. No named test proved it" in github.bodies[pr]


def test_a_workflow_change_is_criteria_unproven_but_never_waits() -> None:
    """AC1: CI never judges its own workflow change, yet the draft is still not called failed."""
    evidence = (CriterionEvidence(n=1, text="x", evidence="Not checked: no test is named."),)
    outcome = attempt_outcome(evidence=evidence)
    reason = ready_on_ci_round.draft_reason(
        outcome,
        criteria={},
        failing_tests=[],
        changed=[".github/workflows/ci.yml"],
        where=("4700", "h", "GH-1"),
    )
    assert reason == ready_on_ci.CRITERIA_UNPROVEN
    assert ready_on_ci_round.WAITING.get("4700") is None


def _reason_for(verification: dict[str, Any]) -> str:
    """The draft reason when the local checks read as ``verification`` and criterion 1 names no test."""
    evidence = (CriterionEvidence(n=1, text="x", evidence="Not checked: no test is named."),)
    outcome = attempt_outcome(evidence=evidence, checks_failed=_a_check_failed(verification))
    where = ("4701", "h", "GH-4701")
    return ready_on_ci_round.draft_reason(
        outcome, criteria={}, failing_tests=[], changed=["src/a.py"], where=where
    )


def test_a_late_skip_read_by_the_delivery_is_criteria_unproven() -> None:
    """AC1, AC3: the delivery's own reading of a late skip, as PR #4645 had, never counts as failed."""
    late = {"results": [late_checks.skipped_result("uv run --all-extras dev-org check")]}
    assert _reason_for(late) == ready_on_ci.CRITERIA_UNPROVEN
    assert ready_on_ci_round.WAITING.get("4701") is not None
    ready_on_ci_round.WAITING.drop("4701")


def test_a_delivery_whose_check_failed_is_never_criteria_unproven() -> None:
    """AC1: only a passing or late-skipped check takes the new path; a red local check stays failed."""
    red = {"results": [{"command": "dev-org check", "passed": False, "tail": ["1 failed"]}]}
    assert _reason_for(red) != ready_on_ci.CRITERIA_UNPROVEN
    ready_on_ci_round.WAITING.drop("4701")


def _stale(pr: str) -> PullRequest:
    old = (NOW - timedelta(days=3)).isoformat()
    return PullRequest(number=pr, branch=f"devorg/{pr}-x", draft=True, partial=True, updated_at=old)


@pytest.mark.parametrize("ci", ["success", "in_progress"])
def test_a_criteria_unproven_draft_is_never_released_as_stale_while_ci_is_green_or_running(ci: str) -> None:
    """AC2, AC3: PR #4628's draft stays open while CI on its head is green or still running."""
    github = FakeGitHub({"tests": ci})
    _open_draft(github, "4628", PASSED_4628)
    service = MergeService(
        gateway=github,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: NOW,
        delivery_running=lambda _issue: False,
    )
    assert service.evaluate(_stale("4628")).reason == UNPROVEN_WAITS
    ready_on_ci_round.WAITING.drop("4628")  # CI failed it: the round forgot it
    assert service.evaluate(_stale("4628")).action == "release"
