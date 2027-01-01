"""A failed local check names the tests and their first error (DEL-R63, issue #5883).

Epic #1277 found drafts whose record said ``failing_tests: []`` while pytest
counted failures. These tests build the ``delivery.ended`` facts from real
check results and a JUnit file, or none, and read the line DEL-E12 shows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.results import junit_results

if TYPE_CHECKING:
    import pathlib

_SUITE = "mkdir -p .devorg && uv run pytest -q --junitxml=.devorg/junit.xml"

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="1" tests="3">
<testcase classname="tests.test_price" name="test_passes" time="0.1"/>
<testcase classname="tests.test_price" name="test_two_decimals" time="0.1">
<failure message="AssertionError: assert '1.5' == '1.50'&#10;where 1.5 = price()">trace</failure></testcase>
<testcase classname="tests.test_cart" name="test_total" time="0.1">
<error message="KeyError: 'eur'">trace</error></testcase>
</testsuite></testsuites>
"""

_TESTS_FAILED = {"command": _SUITE, "passed": False, "tail": ["1 failed, 1 passed, 1 error in 0.30s"]}
_TESTS_PASSED = {"command": _SUITE, "passed": True, "tail": ["3 passed in 0.30s"]}
_TESTS_KILLED = {"command": _SUITE, "passed": False, "tail": ["Killed"]}
_LINT_FAILED = {"command": "uv run ruff check .", "passed": False, "tail": ["src/x.py:3:1: F401 unused"]}
_LINT_PASSED = {"command": "uv run ruff check .", "passed": True, "tail": []}
_ENGLISH_FAILED = {
    "command": "uv run python scripts/english_gate.py",
    "passed": False,
    "tail": ["docs/a.md:4: a Norwegian letter"],
}


def _ended(folder: pathlib.Path, *results: dict[str, object], junit: str | None) -> dict[str, object]:
    """The ``delivery.ended`` facts of checks that gave ``results`` and left ``junit``, or no file."""
    (folder / ".devorg").mkdir(parents=True, exist_ok=True)
    if junit is not None:
        (folder / ".devorg" / "junit.xml").write_text(junit, encoding="utf-8")
    verification = junit_results.with_failed_cases({"results": list(results)}, folder)
    return draft_body.ended_facts(verification, attempt_outcome(evidence=()))


def test_failed_tests_give_the_count_and_each_first_error_line(tmp_path: pathlib.Path) -> None:
    """AC1: the test step failed, so the record counts the tests and gives each first error."""
    facts = _ended(tmp_path, _LINT_PASSED, _TESTS_FAILED, junit=_JUNIT)

    assert facts["local_checks"] == "local checks: 2 tests failed"
    assert facts["failed_check"] == _SUITE
    assert facts["failing_test_errors"] == [
        {"test": "tests/test_price.py::test_two_decimals", "error": "AssertionError: assert '1.5' == '1.50'"},
        {"test": "tests/test_cart.py::test_total", "error": "KeyError: 'eur'"},
    ]


def test_a_failed_lint_or_english_gate_is_named_and_lists_no_tests(tmp_path: pathlib.Path) -> None:
    """AC2: lint or the English gate failed beside a passing test step, with or without results."""
    for name, failed, junit in (
        ("lint", _LINT_FAILED, None),
        ("english", _ENGLISH_FAILED, "<testsuites/>"),
    ):
        facts = _ended(tmp_path / name, failed, _TESTS_PASSED, junit=junit)
        command = str(failed["command"])

        assert facts["failed_check"] == command
        assert facts["local_checks"] == f"local checks: {command} failed"
        assert facts["failing_tests"] == []
        assert facts["failing_test_errors"] == []


def test_unreadable_test_results_are_said_in_words(tmp_path: pathlib.Path) -> None:
    """AC3: a failed test step with no file, a broken one, or none it wrote reads in words."""
    for name, result, junit in (
        ("missing", _TESTS_FAILED, None),
        ("broken", _TESTS_FAILED, "<testsuites><testcase"),
        ("killed", _TESTS_KILLED, None),
    ):
        facts = _ended(tmp_path / name, _LINT_PASSED, result, junit=junit)

        assert facts["local_checks"] == f"local checks: {_SUITE} failed; the test results could not be read"
        assert facts["test_results"] == junit_results.UNREAD_RESULTS
        assert facts["failing_tests"] == [junit_results.UNKNOWN_TESTS]
        assert "failing_test_errors" not in facts


def test_the_test_step_is_known_by_its_command() -> None:
    """The test step is read from a command naming pytest, its JUnit file, or cargo's tests."""
    assert junit_results.runs_tests(_TESTS_PASSED)
    assert junit_results.runs_tests({"command": "cargo test --quiet"})
    assert not junit_results.runs_tests(_LINT_FAILED)
    assert not junit_results.runs_tests("pytest")
