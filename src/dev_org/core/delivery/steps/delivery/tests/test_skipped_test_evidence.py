"""A skipped test reads as skipped, never as not found (issue #2461, epic #1277 cause A1).

A test this machine skips (PostgreSQL unreachable, gitleaks missing) is
neither passed nor failed. Its verdict names the skip and its reason, its
criterion waits for CI in the draft body, and a retry does not count it.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin
from dev_org.core.merge.ci import ci_budget
from dev_org.model.board.lifecycle import AttemptOutcome, attempt_outcome, criterion_evidence
from dev_org.model.results.junit_results import junit_result_for, results_by_name

_STORE = "tests/test_store.py::test_saves_row"
_OK = "tests/test_ok.py::test_works"
_GONE = "tests/test_gone.py::test_gone"


def _results() -> dict[str, str]:
    """JUnit results as pytest writes them: one test skipped for its database, one passed."""
    suite = ET.Element("testsuite", name="pytest")
    skipped = ET.SubElement(suite, "testcase", classname="tests.test_store", name="test_saves_row")
    ET.SubElement(skipped, "skipped", type="pytest.skip", message="PostgreSQL is not reachable")
    ET.SubElement(suite, "testcase", classname="tests.test_ok", name="test_works")
    return results_by_name(suite)


def _line(n: int, named: str, *, changed: bool = False) -> str:
    """The evidence line the delivery writes for the test ``named`` in the real flow."""
    return criterion_evidence(
        n,
        "works",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=junit_result_for(named, _results()),
        test_changed=changed,
        local_checks_passed=True,
    ).evidence


#: The pull request body's criteria part, the one place the draft lists its criteria.
_PART = "_criteria_part"


def _criteria_part(outcome: AttemptOutcome) -> list[str]:
    """The ``## Acceptance criteria`` part the delivery writes into the draft body."""
    part: list[str] = getattr(PrBodyMixin(), _PART)(outcome)
    return part


def _outcome() -> AttemptOutcome:
    """An attempt whose first criterion passed and whose second was skipped here."""
    evidence = tuple(
        criterion_evidence(
            n,
            "works",
            report_present=True,
            named_test=named,
            junit_present=True,
            test_result=junit_result_for(named, _results()),
            test_changed=True,
            local_checks_passed=True,
        )
        for n, named in ((1, _OK), (2, _STORE))
    )
    return attempt_outcome(evidence=evidence)


def test_a_skipped_test_names_its_skip_reason() -> None:
    """AC1: the verdict line says the test was skipped and why, never that it was not found."""
    line = _line(1, _STORE)
    assert "`test_saves_row` was skipped: PostgreSQL is not reachable" in line
    assert "not found" not in line


def test_a_skipped_criterion_waits_for_ci_and_is_not_retried() -> None:
    """AC2: the skipped criterion stays unticked, the body says it waits on CI, no retry counts it."""
    outcome = _outcome()
    ticked = {item.n: item.ticked for item in outcome.evidence}
    assert ticked == {1: True, 2: False}
    body = "\n".join(_criteria_part(outcome))
    assert "Waiting on CI: criterion 2, skipped on this machine" in body
    assert "- [ ] 2." in body
    assert ci_budget.waits_on_ci(outcome)
    assert not ci_budget.counts(outcome)


def test_an_absent_test_still_reads_not_found() -> None:
    """AC3: a test neither in the results nor changed on the branch is still not found."""
    assert _line(3, _GONE) == "Not met: `test_gone` was not found."
    assert "Waiting on CI" not in "\n".join(_criteria_part(_absent_outcome()))


def _absent_outcome() -> AttemptOutcome:
    """An attempt whose only criterion names a test that is not there."""
    evidence = (
        criterion_evidence(
            1,
            "works",
            report_present=True,
            named_test=_GONE,
            junit_present=True,
            test_result=None,
            test_changed=False,
            local_checks_passed=True,
        ),
    )
    return attempt_outcome(evidence=evidence)
