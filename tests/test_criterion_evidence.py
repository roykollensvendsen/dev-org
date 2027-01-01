"""A skipped test reads as skipped, never as not found (issue #1589).

A test skipped on this machine (no PostgreSQL, no gitleaks) has no passed or
failed result. Reading it as missing told each retry to add a test that was
already there. The line names the skip and its reason, and CI decides.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from dev_org.core.merge.ci.ci_budget import counts, waits_on_ci
from dev_org.model.board.lifecycle import CriterionEvidence, attempt_outcome, criterion_evidence
from dev_org.model.results.junit_results import case_result, junit_result_for

_REASON = "PostgreSQL is not reachable"


def _skipped_results() -> dict[str, str]:
    case = ET.Element("testcase", name="test_store")
    ET.SubElement(case, "skipped", message=_REASON)
    return {"test_store": case_result(case)}


def _evidence(named: str, results: dict[str, str] | None, *, changed: bool) -> CriterionEvidence:
    return criterion_evidence(
        1,
        "the store keeps its rows",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=junit_result_for(named.rsplit("::", 1)[-1], results),
        test_changed=changed,
        local_checks_passed=True,
    )


def test_a_skipped_test_is_reported_as_skipped_with_its_reason() -> None:
    """AC1: the line says the test was skipped and why, never "was not found"."""
    line = _evidence("tests/test_db.py::test_store", _skipped_results(), changed=False).evidence
    assert f"`test_store` was skipped: {_REASON}" in line
    assert "was not found" not in line


def test_a_skipped_test_on_the_branch_waits_for_ci_instead_of_failing() -> None:
    """AC2: a skipped test the branch changes leaves its criterion to CI."""
    skipped = _evidence("tests/test_db.py::test_store", _skipped_results(), changed=True)
    unreported = _evidence("tests/test_db.py::test_store", {}, changed=True)
    for evidence in (skipped, unreported):
        assert evidence.evidence.startswith("Skipped here:")
        assert "was not found" not in evidence.evidence
        outcome = attempt_outcome(evidence=(evidence,))
        assert waits_on_ci(outcome)
        assert not counts(outcome)


def test_a_test_that_does_not_exist_is_still_not_found() -> None:
    """AC3: a test absent from both the results and the branch reads "was not found"."""
    evidence = _evidence("tests/test_db.py::test_missing", _skipped_results(), changed=False)
    assert evidence.evidence == "Not met: `test_missing` was not found."
    assert counts(attempt_outcome(evidence=(evidence,)))
