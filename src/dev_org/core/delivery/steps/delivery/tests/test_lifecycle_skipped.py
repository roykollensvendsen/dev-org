"""A named test that the local run skipped reads as skipped, never as not found (issue #2419).

The JUnit text below is what pytest 9 writes for each case, copied from a
real run: a fixture that calls ``pytest.skip`` (issue #291), a ``skipif``
mark (issue #274), and a whole file skipped by ``pytest.importorskip``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.evidence import read_junit_results
from dev_org.model.board.lifecycle import criterion_evidence
from dev_org.model.results.junit_results import junit_result_for

if TYPE_CHECKING:
    import pathlib

JUNIT = """<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">
<testsuite name="pytest" errors="0" failures="0" skipped="4" tests="5">
<testcase classname="" name="tests.test_db_driver"><skipped message="collection skipped">\
('/w/tests/test_db_driver.py', 2, 'Skipped: PostgreSQL driver is not installed')</skipped></testcase>
<testcase classname="tests.test_store" name="test_saves_row"><skipped type="pytest.skip" \
message="PostgreSQL is not reachable">/w/tests/test_store.py:5: PostgreSQL is not reachable</skipped>\
</testcase>
<testcase classname="tests.test_secrets" name="test_scan_finds_key"><skipped type="pytest.skip" \
message="gitleaks is not installed">/w/tests/test_secrets.py:7: gitleaks is not installed</skipped></testcase>
<testcase classname="tests.test_store" name="test_present" time="0.001" />
</testsuite></testsuites>"""


def _line(folder: pathlib.Path, named: str, *, changed: bool = True) -> str:
    """The evidence line the delivery writes for ``named``, read from the checks' JUnit file."""
    (folder / ".devorg").mkdir(exist_ok=True)
    (folder / ".devorg" / "junit.xml").write_text(JUNIT, encoding="utf-8")
    junit = read_junit_results(folder)
    result = junit_result_for(named, junit) or junit_result_for(named.rsplit("::", 1)[-1], junit)
    evidence = criterion_evidence(
        1,
        "criterion",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=result,
        test_changed=changed,
        local_checks_passed=True,
    )
    return evidence.evidence


def test_fixture_skip_reads_skipped_with_its_reason(tmp_path: pathlib.Path) -> None:
    """Issue #291's case: a fixture calls ``pytest.skip`` because PostgreSQL is not reachable."""
    line = _line(tmp_path, "tests/test_store.py::test_saves_row")
    assert "`test_saves_row` was skipped: PostgreSQL is not reachable" in line
    assert "not found" not in line


def test_skipif_reads_skipped_with_its_reason(tmp_path: pathlib.Path) -> None:
    """Issue #274's case: a ``skipif`` mark skips the test because gitleaks is not installed."""
    line = _line(tmp_path, "tests/test_secrets.py::test_scan_finds_key")
    assert "`test_scan_finds_key` was skipped: gitleaks is not installed" in line


def test_test_in_a_file_skipped_whole_reads_skipped(tmp_path: pathlib.Path) -> None:
    """A file ``pytest.importorskip`` skipped whole names no case per test, yet its tests are skipped."""
    line = _line(tmp_path, "tests/test_db_driver.py::test_connects")
    assert "`test_connects` was skipped: PostgreSQL driver is not installed" in line


def test_changed_skipped_test_leaves_its_criterion_to_ci(tmp_path: pathlib.Path) -> None:
    """A skipped test the branch changes is neither ticked nor refused: CI decides."""
    for named in ("tests/test_store.py::test_saves_row", "tests/test_db_driver.py::test_connects"):
        line = _line(tmp_path, named, changed=True)
        assert line.startswith("Skipped here:")
        assert line.endswith("CI decides.")
        assert not line.startswith(("Checked:", "Not met:"))


def test_really_missing_test_still_reads_not_found(tmp_path: pathlib.Path) -> None:
    """A test no case names, in a file pytest did not skip whole, is still not found."""
    assert (
        _line(tmp_path, "tests/test_store.py::test_gone", changed=False)
        == "Not met: `test_gone` was not found."
    )
    assert (
        _line(tmp_path, "tests/test_other.py::test_gone", changed=False)
        == "Not met: `test_gone` was not found."
    )


def test_passing_test_is_still_checked(tmp_path: pathlib.Path) -> None:
    """The module skip lookup leaves a test that ran and passed alone."""
    assert _line(tmp_path, "tests/test_store.py::test_present") == "Checked: `test_present` passed."
