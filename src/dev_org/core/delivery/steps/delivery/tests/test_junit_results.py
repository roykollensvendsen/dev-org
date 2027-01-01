"""A named test's evidence read from a JUnit file as pytest writes it (issue #2520, epic #1277 cause A1).

A test this machine skipped has no passed or failed result, which once read
as "was not found". The fixture below is the JUnit file pytest writes for a
skipped test, a skipped test in a class, and a passing one; the evidence is
read from it the way the delivery reads ``.devorg/junit.xml``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.evidence import read_junit_results
from dev_org.model.board.lifecycle import criterion_evidence
from dev_org.model.results.junit_results import failed_cases, junit_result_for
from dev_org.model.results.verdicts import ci_waiting_line

if TYPE_CHECKING:
    import pathlib

#: The JUnit file pytest 8 wrote for ``tests/test_db.py`` with two skipped tests and one passing.
_PYTEST_JUNIT = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="2" tests="3">'
    '<testcase classname="tests.test_db" name="test_saves_row" time="0.001">'
    '<skipped type="pytest.skip" message="PostgreSQL is not reachable">'
    "/tmp/x/tests/test_db.py:2: PostgreSQL is not reachable</skipped></testcase>"
    '<testcase classname="tests.test_db" name="test_works" time="0.001" />'
    '<testcase classname="tests.test_db.TestScan" name="test_scans" time="0.001">'
    '<skipped type="pytest.skip" message="gitleaks is not installed">'
    "/tmp/x/tests/test_db.py:7: gitleaks is not installed</skipped></testcase>"
    "</testsuite></testsuites>"
)


def _line(folder: pathlib.Path, named: str, *, changed: bool = False) -> str:
    """The evidence line for ``named``, read from the JUnit fixture in ``folder`` as the delivery reads it."""
    (folder / ".devorg").mkdir(exist_ok=True)
    (folder / ".devorg" / "junit.xml").write_text(_PYTEST_JUNIT, encoding="utf-8")
    junit = read_junit_results(folder)
    result = junit_result_for(named, junit) or junit_result_for(named.rsplit("::", 1)[-1], junit)
    return criterion_evidence(
        1,
        "works",
        report_present=True,
        named_test=named,
        junit_present=junit is not None,
        test_result=result,
        test_changed=changed,
        local_checks_passed=True,
    ).evidence


def test_skipped_test_reads_as_skipped_with_pytest_reason(tmp_path: pathlib.Path) -> None:
    """A skipped test, in a module or a class, names its skip and reason, never "not found"."""
    plain = _line(tmp_path, "tests/test_db.py::test_saves_row")
    in_class = _line(tmp_path, "tests/test_db.py::TestScan::test_scans")

    assert "`test_saves_row` was skipped: PostgreSQL is not reachable" in plain
    assert "`TestScan::test_scans` was skipped: gitleaks is not installed" in in_class
    assert "not found" not in plain + in_class


def test_skipped_test_the_branch_changes_is_left_for_ci(tmp_path: pathlib.Path) -> None:
    """A skipped test the branch changes is not refused, and the body line says CI decides it."""
    line = _line(tmp_path, "tests/test_db.py::test_saves_row", changed=True)

    assert not line.startswith("Not met")
    assert line.endswith("CI decides.")
    waiting = ci_waiting_line([(2, line)])
    assert waiting is not None
    assert waiting.startswith("Waiting on CI: criterion 2")


def test_skipped_absent_and_passed_tests_each_read_their_own_line(tmp_path: pathlib.Path) -> None:
    """Skipped, absent and passed tests from the same JUnit file get three different lines."""
    skipped = _line(tmp_path, "tests/test_db.py::test_saves_row", changed=True)
    absent = _line(tmp_path, "tests/test_db.py::test_gone")
    passed = _line(tmp_path, "tests/test_db.py::test_works", changed=True)

    assert "was skipped: PostgreSQL is not reachable" in skipped
    assert absent == "Not met: `test_gone` was not found."
    assert passed == "Checked: `test_works` passed."


def test_unreadable_file_is_told_apart_from_a_run_without_failures(tmp_path: pathlib.Path) -> None:
    """A missing, empty or broken file gives None; a readable run where nothing failed gives an empty list."""
    path = tmp_path / "junit.xml"
    assert failed_cases(path) is None
    path.write_text("", encoding="utf-8")
    assert failed_cases(path) is None
    path.write_text("<testsuites><testcase", encoding="utf-8")
    assert failed_cases(path) is None
    path.write_text(_PYTEST_JUNIT, encoding="utf-8")
    assert failed_cases(path) == []


def test_failed_and_errored_tests_give_their_first_error_line(tmp_path: pathlib.Path) -> None:
    """The message's first line is given, else the text's, else a note that there is none."""
    path = tmp_path / "junit.xml"
    path.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="tests.test_db" name="test_fails">'
        '<failure message="assert 1 == 2&#10;second line">traceback</failure></testcase>'
        '<testcase classname="tests.test_db.TestScan" name="test_errors">'
        "<error>\nfixture broke\nsecond line</error></testcase>"
        '<testcase classname="tests.test_db" name="test_silent"><failure /></testcase>'
        '<testcase classname="tests.test_db"><failure message="no name" /></testcase>'
        '<testcase classname="tests.test_db" name="test_works" />'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )

    assert failed_cases(path) == [
        {"kind": "test", "name": "tests/test_db.py::test_fails", "error": "assert 1 == 2"},
        {"kind": "test", "name": "tests/test_db.py::TestScan::test_errors", "error": "fixture broke"},
        {"kind": "test", "name": "tests/test_db.py::test_silent", "error": "(no message)"},
    ]
