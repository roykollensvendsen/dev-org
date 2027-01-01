"""An unchanged passing test counts as a criterion's evidence (issue #1689).

In epic #1277 two drafts were refused because the test named for a
criterion already stood on main and passed, but the branch did not change
it: PR #1275 (issue #1248) and PR #1269 (issue #272). These tests replay
both cases through the evidence line and the attempt's outcome, and pin
the line's words, so they fail on the old wording and the old rule.
"""

from __future__ import annotations

import pytest

from dev_org.model.board.lifecycle import (
    OUTCOME_COMPLETE,
    OUTCOME_FAILED,
    CriterionEvidence,
    attempt_outcome,
    criterion_evidence,
)

#: The criteria and named tests of the two refused drafts, as their reports named them.
CASES = [
    pytest.param(
        "tests/test_slice_parser.py::test_criteria_keep_their_numbers",
        "Criteria keep the numbers the issue gave them.",
        id="issue-1248-pr-1275",
    ),
    pytest.param(
        "src/dev_org/core/board/loop/board_loop/tests/test_board.py::test_board_lists_open_issues",
        "The board lists the open issues.",
        id="issue-272-pr-1269",
    ),
]


def _evidence(named: str, text: str, *, result: str | None, changed: bool = False) -> CriterionEvidence:
    return criterion_evidence(
        1,
        text,
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=result,
        test_changed=changed,
        local_checks_passed=True,
    )


@pytest.mark.parametrize(("named", "text"), CASES)
def test_an_unchanged_test_that_passed_is_evidence_and_says_so(named: str, text: str) -> None:
    shown = named.rsplit("::", 1)[-1]
    evidence = _evidence(named, text, result="passed")
    assert evidence.evidence == f"Checked: `{shown}` passed (unchanged on this branch)."
    assert evidence.ticked
    assert attempt_outcome(evidence=(evidence,)).kind == OUTCOME_COMPLETE


@pytest.mark.parametrize(("named", "text"), CASES)
def test_a_changed_test_that_passed_keeps_the_plain_line(named: str, text: str) -> None:
    shown = named.rsplit("::", 1)[-1]
    evidence = _evidence(named, text, result="passed", changed=True)
    assert evidence.evidence == f"Checked: `{shown}` passed."


@pytest.mark.parametrize(("named", "text"), CASES)
def test_a_made_up_test_that_neither_exists_nor_ran_is_not_found(named: str, text: str) -> None:
    made_up = named + "_that_nobody_wrote"
    shown = made_up.rsplit("::", 1)[-1]
    evidence = _evidence(made_up, text, result=None)
    assert evidence.evidence == f"Not met: `{shown}` was not found."
    assert not evidence.ticked
    assert attempt_outcome(evidence=(evidence,)).kind == OUTCOME_FAILED
