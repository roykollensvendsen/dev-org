"""A passing test the branch left unchanged still proves its criterion (issue #1603).

Issue #1248 (PR #1275) named a test that already stood on main and passed
in the local checks. The old rule wanted the branch to change a line inside
it, so the criterion read "was not found" and the issue was released.
"""

from __future__ import annotations

from dev_org.model.board.lifecycle import criterion_evidence

NAMED = "tests/test_slice_parser.py::test_criteria_keep_their_numbers"
TEXT = "Criteria keep the numbers the issue gives them."


def _line(*, test_result: str | None, test_changed: bool) -> tuple[str, bool]:
    evidence = criterion_evidence(
        1,
        TEXT,
        report_present=True,
        named_test=NAMED,
        junit_present=True,
        test_result=test_result,
        test_changed=test_changed,
        local_checks_passed=True,
    )
    return evidence.evidence, evidence.ticked


def test_issue_1248_unchanged_passing_test_ticks_its_criterion() -> None:
    assert _line(test_result="passed", test_changed=False) == (
        "Checked: `test_criteria_keep_their_numbers` passed (unchanged on this branch).",
        True,
    )


def test_a_changed_passing_test_keeps_the_plain_checked_line() -> None:
    assert _line(test_result="passed", test_changed=True) == (
        "Checked: `test_criteria_keep_their_numbers` passed.",
        True,
    )


def test_a_test_found_nowhere_is_still_not_found() -> None:
    assert _line(test_result=None, test_changed=False) == (
        "Not met: `test_criteria_keep_their_numbers` was not found.",
        False,
    )


def test_an_unchanged_test_that_failed_still_refuses_its_criterion() -> None:
    assert _line(test_result="failed", test_changed=False) == (
        "Not met: `test_criteria_keep_their_numbers` failed.",
        False,
    )
