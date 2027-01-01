"""A red-main mend's draft turns ready as soon as CI is green (issue #4656).

On 26.12 the main watch filed issue #4650 for a red main, and PR #4653 mended
it in ten minutes, but the draft sat green for half an hour: the watch's
criteria name their tests in the issue, not in a report, so it never waited
on CI and nothing turned it ready.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import draft_body, ready_on_ci, ready_on_ci_round
from dev_org.core.merge.main_watch import mend_ready
from dev_org.model.board.lifecycle import OUTCOME_FAILED, AttemptOutcome, CriterionEvidence

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

#: The test that turned main red on 26.12.
_RED = "tests/test_flow_guide.py::test_the_guide_has_room_for_one_more_file_line"


class FakeGitHub:
    """CI's checks per head, the pull request as it stands, and what was turned ready."""

    def __init__(self, checks: dict[str, dict[str, str]], *, refuse: bool = False) -> None:
        self.checks = checks
        self.refuse = refuse
        self.ready: list[str] = []
        self.bodies: dict[str, str] = {}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks.get(sha, {})

    def pr_head(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "open", "merged": False, "head": "4653head", "draft": True, "body": ""}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        if self.refuse:
            message = "GitHub still shows it a draft"
            raise RuntimeError(message)
        self.ready.append(pr)


def _issue_4650_outcome() -> AttemptOutcome:
    """The ending of PR #4653: the watch's two criteria, neither checked by a named test in the report."""
    evidence = (
        CriterionEvidence(n=1, text="The checks on main are green again.", evidence="Not checked: no test."),
        CriterionEvidence(n=2, text=f"`{_RED}` passes.", evidence="Not checked: no test is named."),
    )
    return AttemptOutcome(kind=OUTCOME_FAILED, evidence=evidence, checks_failed=False)


def _keep_4653() -> dict[str, object]:
    """The delivery's own draft step for PR #4653, with a local run that passed."""
    verification: dict[str, object] = {"results": [{"command": "pytest", "passed": True, "tail": []}]}
    return draft_body.kept_facts(
        verification, _issue_4650_outcome(), {}, ["docs/flow-guide.md"], ("4653", "4653head", "GH-4650")
    )


def _events() -> tuple[list[tuple[str, dict[str, object]]], Callable[[str, dict[str, object]], None]]:
    seen: list[tuple[str, dict[str, object]]] = []
    return seen, lambda name, payload: seen.append((name, payload))


def test_the_criteria_of_both_red_main_issues_name_their_test() -> None:
    """The watch's "passes." and the mend's "passes on main." criteria both name the test; others none."""
    assert mend_ready.mended_test(f"`{_RED}` passes.") == _RED
    assert mend_ready.mended_test(f"`{_RED}` passes on main.") == _RED
    assert mend_ready.mended_tests(["The checks on main are green again.", "works"]) == ()


def test_issue_4650s_draft_turns_ready_on_a_green_ci() -> None:
    """AC3 and AC1: the replayed draft waits on CI, and a green CI on its head turns it ready."""
    github = FakeGitHub({"4653head": {"test": "success", "lint": "success"}})
    facts = _keep_4653()
    assert facts["draft_reason"] == ready_on_ci.WAITING_ON_CI
    _seen, emit = _events()
    outcomes = ready_on_ci_round.look_round(github, emit)
    assert outcomes == {"4653": ready_on_ci.READY}
    assert github.ready == ["4653"]
    assert ready_on_ci_round.WAITING.get("4653") is None
    assert "Closes #4650" in github.bodies["4653"]


def test_the_trace_names_the_test_the_draft_mended() -> None:
    """AC2: ``delivery.ready_on_ci`` names the test that turned main red."""
    github = FakeGitHub({"4653head": {"test": "success"}})
    _keep_4653()
    seen, emit = _events()
    ready_on_ci_round.look_round(github, emit)
    ready = [payload for name, payload in seen if name == ready_on_ci.READY_EVENT]
    assert ready == [{"pr": "4653", "head": "4653head", "local_failures": [], "mends": [_RED]}]


def test_a_mend_green_but_still_a_draft_for_ten_minutes_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: a mend GitHub will not turn ready keeps waiting, and after ten minutes an event names it."""
    clock = [dt.datetime(2026, 12, 26, 5, 59, tzinfo=dt.UTC)]
    stuck = mend_ready.StuckMends(now=lambda: clock[0])
    monkeypatch.setattr(ready_on_ci_round, "STUCK", stuck)
    github = FakeGitHub({"4653head": {"test": "success"}}, refuse=True)
    _keep_4653()
    seen, emit = _events()
    for minutes in (0, 5, 11, 15):
        clock[0] = dt.datetime(2026, 12, 26, 5, 59, tzinfo=dt.UTC) + dt.timedelta(minutes=minutes)
        assert ready_on_ci_round.look_round(github, emit) == {"4653": ready_on_ci.GREEN_DRAFT}
    told = [payload for name, payload in seen if name == mend_ready.STUCK_EVENT]
    assert told == [{"pr": "4653", "mends": [_RED], "minutes": 11}]
    assert ready_on_ci_round.WAITING.get("4653") is not None
    ready_on_ci_round.WAITING.drop("4653")


def test_a_mend_that_changes_ci_itself_never_waits() -> None:
    """A change to CI's own workflow is judged by its local run as before."""
    outcome = _issue_4650_outcome()
    reason = ready_on_ci_round.draft_reason(
        outcome, criteria={}, failing_tests=[], changed=[".github/workflows/ci.yml"], where=("9", "h", "GH-9")
    )
    assert reason == ready_on_ci.CRITERIA_UNPROVEN  # its checks passed: never "failed" (issue #4675)
    assert ready_on_ci_round.WAITING.get("9") is None
