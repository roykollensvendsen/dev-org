"""A passing test already on main proves its criterion (t-GH-1290).

dev-org used to tick a criterion only when the branch changed a line inside
the named test. A test that already stands on main, and proves the
criterion as it is, gave the branch no reason to change it, so the rule
could never be met: PR #1275 (issue #1248) and PR #1269 (issue #272) were
refused this way on 17 December.
"""

from __future__ import annotations

from dev_org.model.board.lifecycle import criterion_evidence

NAMED = "tests/test_cart.py::test_cart_total_includes_shipping"
TEXT = "The cart total includes shipping."


def _evidence(*, test_result: str | None, local_checks_passed: bool = True) -> tuple[str, bool]:
    line = criterion_evidence(
        1,
        TEXT,
        report_present=True,
        named_test=NAMED,
        junit_present=True,
        test_result=test_result,
        test_changed=False,
        local_checks_passed=local_checks_passed,
    )
    return line.evidence, line.ticked


def test_an_unchanged_test_that_passed_ticks_its_criterion() -> None:
    assert _evidence(test_result="passed") == (
        "Checked: `test_cart_total_includes_shipping` passed (unchanged on this branch).",
        True,
    )


def test_a_test_the_branch_neither_has_nor_runs_is_still_not_found() -> None:
    assert _evidence(test_result=None) == (
        "Not met: `test_cart_total_includes_shipping` was not found.",
        False,
    )


def test_an_unchanged_test_that_failed_is_not_met() -> None:
    assert _evidence(test_result="failed") == (
        "Not met: `test_cart_total_includes_shipping` failed.",
        False,
    )


def test_an_unchanged_test_under_failing_checks_is_only_claimed() -> None:
    assert _evidence(test_result="passed", local_checks_passed=False) == (
        "Claimed: `test_cart_total_includes_shipping` passed; the checks did not.",
        False,
    )
