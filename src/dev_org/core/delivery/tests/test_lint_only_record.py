"""A delivery whose lint gate alone failed says so, not that its test results were unread (issue #6329).

PR #6326's record read "the test results could not be read" while its JUnit
file held 299 tests and no failure: ruff's closing ``Found 1 error.`` was taken
for pytest's count of an errored test.
"""

from __future__ import annotations

from dev_org.core import draft_body
from dev_org.core.junit_results import JUNIT_FAILED, UNKNOWN_TESTS, UNREAD_RESULTS

_CHECK = "uv run --all-extras dev-org check"
_GATE = "uv run ruff check --output-format concise --quiet ."
_FINDING = "src/dev_org/core/quality/trial.py:117:12: PLC0207 [*] Accessing only the first element"


def _lint_only(junit: list[object] | None) -> dict[str, object]:
    """The verification of PR #6326: the lint gate failed inside the check, the tests passed."""
    tail = [f"gate failed: {_GATE}", _FINDING, "Found 1 error.", "[*] 1 fixable with the `--fix` option."]
    verification: dict[str, object] = {"results": [{"command": _CHECK, "passed": False, "tail": tail}]}
    return verification if junit is None else verification | {JUNIT_FAILED: junit}


def test_a_lint_only_failure_like_pr_6326_names_the_lint_gate_in_the_record() -> None:
    """AC3: the record names the failed lint gate and never says the results were unread."""
    record = draft_body.failed_tests_record(_lint_only([]))

    line = str(record["local_checks"])
    assert UNREAD_RESULTS not in line
    assert "test_results" not in record
    assert _GATE in line
    assert "no test failed" in line
    assert draft_body.unknown_tests(_lint_only([])) == []


def test_a_counted_pytest_failure_still_reads_as_unknown_tests() -> None:
    """The test runner's own count of an errored test still marks the tests as unknown."""
    verification = {"results": [{"command": _CHECK, "passed": False, "tail": ["1 error in 3.2s"]}]}
    assert draft_body.unknown_tests(verification) == [UNKNOWN_TESTS]
