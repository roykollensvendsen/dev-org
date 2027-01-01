"""Failed local checks name each failing test and its error (DEL-R63, issue #5843).

An attempt whose local checks failed could end with nothing the retry
could act on. These tests feed the record builder a real JUnit file with
two failures and a failing lint run, and read the ``delivery.ended`` facts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.results import junit_results

if TYPE_CHECKING:
    import pathlib

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="0" failures="2" tests="3">
<testcase classname="tests.test_price" name="test_passes" time="0.1"/>
<testcase classname="tests.test_price" name="test_two_decimals" time="0.1">
<failure message="AssertionError: assert '1.5' == '1.50'&#10;second line">trace</failure></testcase>
<testcase classname="tests.test_price.TestRound" name="test_once" time="0.1">
<failure message="AssertionError: rounded twice">trace</failure></testcase>
</testsuite></testsuites>
"""

_PASSING_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="0" failures="0" tests="1">
<testcase classname="tests.test_price" name="test_passes" time="0.1"/>
</testsuite></testsuites>
"""

_LINT_FAILED = {"command": "ruff check .", "passed": False, "tail": ["src/x.py:3:1: F401 unused import"]}
_LINT_PASSED = {"command": "ruff check .", "passed": True, "tail": []}
_TESTS_FAILED = {"command": "pytest", "passed": False, "tail": ["2 failed, 1 passed in 0.30s"]}
_TESTS_PASSED = {"command": "pytest", "passed": True, "tail": ["3 passed in 0.30s"]}


def _record(folder: pathlib.Path, *results: dict[str, object], junit: str) -> dict[str, object]:
    """The ``delivery.ended`` facts of checks that gave ``results`` and left ``junit``."""
    (folder / ".devorg").mkdir(parents=True, exist_ok=True)
    (folder / ".devorg" / "junit.xml").write_text(junit, encoding="utf-8")
    verification = junit_results.with_failed_cases({"results": list(results)}, folder)
    return draft_body.ended_facts(verification, attempt_outcome(evidence=()))


def test_failed_tests_are_named_with_their_first_error_line(tmp_path: pathlib.Path) -> None:
    """AC1: the record names the test check, each failed test and its first error line."""
    facts = _record(tmp_path, _LINT_PASSED, _TESTS_FAILED, junit=_JUNIT)

    assert facts["failed_check"] == "pytest"
    assert facts["failing_tests"] == [
        "tests/test_price.py::test_two_decimals",
        "tests/test_price.py::TestRound::test_once",
    ]
    assert facts["failing_test_errors"] == [
        {"test": "tests/test_price.py::test_two_decimals", "error": "AssertionError: assert '1.5' == '1.50'"},
        {"test": "tests/test_price.py::TestRound::test_once", "error": "AssertionError: rounded twice"},
    ]
    assert facts["local_checks"] == "local checks: 2 tests failed"


def test_a_failed_linter_is_named_with_its_first_error_and_no_tests(tmp_path: pathlib.Path) -> None:
    """AC2: a failed check that runs no tests is named with its first error line, and lists none."""
    facts = _record(tmp_path, _LINT_FAILED, _TESTS_PASSED, junit=_PASSING_JUNIT)

    assert facts["failed_check"] == "ruff check ."
    assert facts["first_error"] == "src/x.py:3:1: F401 unused import"
    assert facts["failing_tests"] == []
    assert facts["failing_test_errors"] == []
    assert facts["local_checks"] == "local checks: ruff check . failed"


def test_a_junit_file_with_two_failures_and_a_failing_lint_give_both_records(tmp_path: pathlib.Path) -> None:
    """AC3: the tests' record and the linter's record, from one JUnit file and one lint run."""
    tests = _record(tmp_path / "tests", _LINT_FAILED, _TESTS_FAILED, junit=_JUNIT)
    lint = _record(tmp_path / "lint", _LINT_FAILED, _TESTS_PASSED, junit=_PASSING_JUNIT)

    assert (tests["failed_check"], tests["local_checks"]) == ("pytest", "local checks: 2 tests failed")
    assert tests["failing_tests"] == [
        "tests/test_price.py::test_two_decimals",
        "tests/test_price.py::TestRound::test_once",
    ]
    assert tests["failing_test_errors"] == [
        {"test": "tests/test_price.py::test_two_decimals", "error": "AssertionError: assert '1.5' == '1.50'"},
        {"test": "tests/test_price.py::TestRound::test_once", "error": "AssertionError: rounded twice"},
    ]
    assert (lint["failed_check"], lint["first_error"]) == ("ruff check .", "src/x.py:3:1: F401 unused import")
    assert lint["failing_test_errors"] == []
