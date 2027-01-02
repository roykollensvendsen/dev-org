"""A kept draft's body and trace show its latest failure (issue #1117).

A failed delivery keeps its draft pull request open so the next attempt
continues it (issue #942). Opening a pull request on a branch that already
has one returns the existing pull request untouched, so the draft's body kept
the first attempt's check result for every later attempt, and the
``delivery.ended`` record said only that a draft was opened. Now each attempt
that ends on a draft writes its own body over the old one, and the ending
record names the failing tests and the criteria that were not checked.

This module is pure policy over a contract: it asks the gateway only to
replace a pull request's body, never how (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.merge.ci import ci_budget
from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.model.results.junit_results import (
    HEAD_NOT_CHECKED,
    JUNIT_FAILED,
    UNKNOWN_TESTS,
    UNREAD_RESULTS,
    counted_failures,
    failed_on_tests,
    failures,
    results_of,
    runs_tests,
    test_source,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.model.board.lifecycle import AttemptOutcome

#: The most failing tests ``delivery.ended`` names, so a broken suite does not flood it.
MOST_TESTS = 10

#: The status line of a draft whose checks failed, and the one it reads while it waits on CI.
_CHECKS_FAILED_LINE = "Status: checks failed."
_WAITING_LINE = f"Status: {ready_on_ci.WAITING_ON_CI}."
#: The status line of a draft whose checks passed while a criterion was not checked.
_NOT_CHECKED_LINE = "Status: criteria not checked."


@runtime_checkable
class PrBodyEditor(Protocol):
    """What rewriting a kept draft's body needs from the gateway."""

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the body of pull request ``pr`` with ``body``."""
        ...


def refresh(gateway: object, *, pr: object, body: str, draft: bool) -> bool:
    """Write this attempt's body over a draft's old one; True when it was written.

    A fresh pull request already carries ``body``, so the write changes
    nothing there; a continued draft gets this attempt's commit, time and
    check output. A gateway that cannot edit, or an edit that fails, leaves
    the old body and never stops the delivery.
    """
    if not draft or not pr or not isinstance(gateway, PrBodyEditor):
        return False
    try:
        gateway.edit_pr_body(pr=str(pr), body=waiting_status(body, pr=pr))
    except OSError, RuntimeError, ValueError:
        return False
    return True


def waiting_status(body: str, *, pr: object) -> str:
    """``body`` with its status saying ``waiting on CI`` when draft ``pr`` waits on CI (issue #1272).

    The reason was recorded only in the trace, so a waiting draft still read
    ``Status: checks failed.`` on the pull request itself.
    """
    waiting = ready_on_ci_round.WAITING.get(str(pr))
    if waiting is None:
        return body
    if waiting.unproven:
        return body.replace(_NOT_CHECKED_LINE, unproven_line(waiting.unproven), 1)
    return body.replace(_CHECKS_FAILED_LINE, _WAITING_LINE, 1)


def unproven_line(numbers: tuple[str, ...]) -> str:
    """The status line of a draft whose local checks passed but named no test for ``numbers`` (#4675)."""
    listed = ", ".join(numbers)
    return (
        f"Status: {ready_on_ci.CRITERIA_UNPROVEN}. The local checks passed, but no named test "
        f"proved criteria {listed}; it turns ready on a green CI."
    )


def failing_tests(verification: dict[str, object]) -> list[str]:
    """The failing tests the local checks named, at most ``MOST_TESTS``."""
    found = failures(verification)
    return [item["name"] for item in found if item.get("kind") == "test"][:MOST_TESTS]


def unknown_tests(verification: dict[str, object]) -> list[str]:
    """``[UNKNOWN_TESTS]`` when a check failed on tests no result names, else nothing (DEL-R63).

    That is pytest counting a failure, or a failed check with no readable
    JUnit file, so the record never shows an empty list for a red suite.
    """
    suspects = _test_checks_failed(verification)
    if not suspects or verification.get(HEAD_NOT_CHECKED):  # no check ran on this head (issue #5121)
        return []
    unread = JUNIT_FAILED not in verification
    return [UNKNOWN_TESTS] if unread or counted_failures(suspects) else []


def _test_checks_failed(verification: dict[str, object]) -> list[object]:
    """The failed checks that may have failed on tests (issue #5883).

    That is the test step when the run shows which one it is, so a failed
    linter beside a passing test step lists no tests; else every failed check.
    """
    results = [result for result in results_of(verification) if isinstance(result, dict)]
    steps = [result for result in results if runs_tests(result) or failed_on_tests(result)]
    return [result for result in steps or results if not result.get("passed")]


def failed_tests_record(verification: dict[str, object]) -> dict[str, object]:
    """The failed check, its first error line and each failed test's, for ``delivery.ended`` (DEL-R63).

    ``local_checks`` reads as DEL-E12 does: ``local checks: 2 tests failed``,
    or ``local checks: <check> failed`` when no test failed, as for a linter.
    Tests that failed with no readable results say so in words (issue #5883).
    """
    found = failures(verification)
    checks = [item for item in found if item.get("kind") == "check"]
    if not checks:
        return {}
    tests = [item for item in found if item.get("kind") == "test"]
    unread = not tests and bool(unknown_tests(verification))
    check = _check_that_failed(verification, checks, tested=bool(tests) or unread)
    record: dict[str, object] = {"failed_check": check["name"], "first_error": check.get("error", "")}
    if unread:
        return record | {"test_results": UNREAD_RESULTS, "local_checks": unread_line(check["name"])}
    errors = [{"test": item["name"], "error": item.get("error", "")} for item in tests]
    return record | {
        "failing_test_errors": errors[:MOST_TESTS],
        "local_checks": _named_line(verification, check["name"], len(tests)),
    }


#: How ``dev-org check`` names a gate that failed in its output.
GATE_FAILED = "gate failed: "


def failed_gate(verification: dict[str, object], check: str) -> str:
    """The last gate ``check``'s output names as failed, as its lint gate; else ``check`` (issue #6329)."""
    gates = [
        line.removeprefix(GATE_FAILED)
        for line in _tail_of(verification, check)
        if line.startswith(GATE_FAILED)
    ]
    return gates[-1] if gates else check


def _tail_of(verification: dict[str, object], check: str) -> list[str]:
    """The output lines the failed ``check`` kept; none when it is not there."""
    for result in results_of(verification):
        if (
            isinstance(result, dict)
            and result.get("command") == check
            and isinstance(result.get("tail"), list)
        ):
            return [str(line) for line in result["tail"]]
    return []


def _named_line(verification: dict[str, object], check: str, tests: int) -> str:
    """The local checks' line: the tests that failed, else the gate that did (issue #6329)."""
    return checks_line(check if tests else failed_gate(verification, check), tests)


def unread_line(check: str) -> str:
    """The local checks' line when ``check`` failed on tests whose results could not be read."""
    return f"local checks: {check} failed; {UNREAD_RESULTS}"


def _check_that_failed(
    verification: dict[str, object], checks: list[dict[str, str]], *, tested: bool
) -> dict[str, str]:
    """The failed check the record names: the one that ran the failed tests, else the first."""
    failed = _test_checks_failed(verification)
    on_tests = {str(result.get("command", "")) for result in failed if isinstance(result, dict)}
    named = [check for check in checks if check["name"] in on_tests] if tested else []
    return (named or checks)[0]


def checks_line(check: str, tests: int) -> str:
    """What the local checks' failure reads as in DEL-E12: ``local checks: 2 tests failed``."""
    if not tests:
        return f"local checks: {check} failed"
    return f"local checks: {tests} {'test' if tests == 1 else 'tests'} failed"


def checks_failure(verification: dict[str, object]) -> dict[str, object]:
    """The first failed local check, its failing tests and first error line, for the summary.

    The loop compares the check and its first error line across issues to
    tell a fault on the hub from one in the issue (issue #4791, issue #5428).
    """
    found = failures(verification)
    checks = [item for item in found if item.get("kind") == "check"]
    if not checks:
        return {}
    first = checks[0]
    return {
        "failed_check": first["name"],
        "failing_tests": failing_tests(verification),
        "first_error": first.get("error", ""),
    }


def unchecked_criteria(outcome: AttemptOutcome) -> list[dict[str, object]]:
    """Each criterion that is not ``Checked``, with its evidence line saying why."""
    return [{"criterion": item.n, "why": item.evidence} for item in outcome.evidence if not item.ticked]


def ended_facts(verification: dict[str, object], outcome: AttemptOutcome) -> dict[str, object]:
    """What ``delivery.ended`` adds for a draft: failing tests, where they were read, unchecked criteria.

    The source is ``output`` or ``junit``, and ``unknown`` when neither named a test (issue #1175).
    A head no general local check ran on says so, never an earlier run's tests (issue #5121).
    """
    return {
        "failing_tests": failing_tests(verification) or unknown_tests(verification),
        "failing_tests_source": test_source(verification),
        "unchecked_criteria": unchecked_criteria(outcome),
        "head_checked_locally": not verification.get(HEAD_NOT_CHECKED),
    } | failed_tests_record(verification)


def kept_facts(
    verification: dict[str, object],
    outcome: AttemptOutcome,
    criteria: Mapping[str, str],
    changed: list[str],
    where: tuple[object, str, str],
) -> dict[str, object]:
    """The draft's facts with its reason: ``waiting on CI`` or ``checks failed`` (issue #1264).

    ``where`` is the pull request, its head and the issue.
    """
    facts = ended_facts(verification, outcome)
    named = [item["name"] for item in failures(verification) if item.get("kind") == "test"]
    reason = ready_on_ci_round.draft_reason(
        outcome, criteria=criteria, failing_tests=named, changed=changed, where=where
    )
    # The changed files let the loop tell a test none of the deliveries touched (issue #1893).
    counted = {ci_budget.COUNTED: ci_budget.counts(outcome), "changed_files": list(changed)}
    return facts | {"draft_reason": reason} | counted  # issue #1308
