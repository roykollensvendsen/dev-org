"""A test skipped on this machine is reported as skipped, not as not found (issue #4334).

Issue #291 and issue #274 named a PostgreSQL test and a gitleaks test that
this machine skipped. The evidence said the test "was not found", the retry
hunted for a test that was already there, and all three attempts were spent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.delivery.steps.delivery.engine_report import EngineReport
from dev_org.core.delivery.steps.delivery.evidence import (
    BranchHead,
    branch_holds_test,
    criterion_evidence_lines,
    read_junit_results,
)
from dev_org.model.board.lifecycle import attempt_outcome

if TYPE_CHECKING:
    from pathlib import Path

_ISSUE = """## Why

The store keeps its rows in PostgreSQL.

## Acceptance criteria

- [ ] 1. A row written to the store is read back.
"""

_NAMED = "tests/test_store_pg.py::test_a_row_is_read_back"

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="2" skipped="1">
<testcase classname="tests.test_store_pg" name="test_a_row_is_read_back">
<skipped type="pytest.skip" message="no PostgreSQL running">no PostgreSQL running</skipped>
</testcase>
<testcase classname="tests.test_other" name="test_other"/>
</testsuite></testsuites>
"""

_TEST_FILE = "def test_a_row_is_read_back():\n    assert True\n"


def _no_git(*_args: str) -> str:
    return ""


def _line(junit: dict[str, str] | None, *, present: bool) -> str:
    """The evidence line for criterion 1 when the branch leaves the named test unchanged."""
    (evidence,) = criterion_evidence_lines(
        {"body": _ISSUE},
        report=EngineReport(criteria={"1": _NAMED}),
        verification={"results": [{"passed": True}]},
        junit=junit,
        head=BranchHead(
            git=_no_git,
            name="devorg/291",
            test_changed=lambda _test: False,
            test_present=lambda _test: present,
        ),
    )
    return evidence.evidence


def _read_junit(tmp_path: Path) -> dict[str, str] | None:
    (tmp_path / ".devorg").mkdir()
    (tmp_path / ".devorg" / "junit.xml").write_text(_JUNIT, encoding="utf-8")
    return read_junit_results(tmp_path)


def test_a_junit_skip_reads_as_skipped_with_its_reason(tmp_path: Path) -> None:
    line = _line(_read_junit(tmp_path), present=True)
    assert "`test_a_row_is_read_back` was skipped: no PostgreSQL running" in line
    assert "was not found" not in line


def test_a_test_on_the_branch_the_results_do_not_hold_reads_as_skipped() -> None:
    line = _line({"test_other": "passed"}, present=True)
    assert "`test_a_row_is_read_back` was skipped:" in line
    assert "was not found" not in line


def test_a_test_missing_from_the_results_and_the_branch_is_not_found() -> None:
    line = _line({"test_other": "passed"}, present=False)
    assert line == "Not met: `test_a_row_is_read_back` was not found."


def test_the_branch_head_is_read_for_the_named_test(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_store_pg.py").write_text(_TEST_FILE, encoding="utf-8")
    assert branch_holds_test(tmp_path, _NAMED)
    assert branch_holds_test(tmp_path, f"{_NAMED}[1]")
    assert not branch_holds_test(tmp_path, "tests/test_store_pg.py::test_gone")
    assert not branch_holds_test(tmp_path, "tests/test_absent.py::test_a_row_is_read_back")
    assert not branch_holds_test(tmp_path, "test_a_row_is_read_back")


def test_the_retry_brief_repeats_the_skip_and_its_reason(tmp_path: Path) -> None:
    junit = _read_junit(tmp_path)
    (evidence,) = criterion_evidence_lines(
        {"body": _ISSUE},
        report=EngineReport(criteria={"1": _NAMED}),
        verification={"results": [{"passed": True}]},
        junit=junit,
        head=BranchHead(git=_no_git, name="devorg/291", test_changed=lambda _test: False),
    )
    outcome = attempt_outcome(evidence=(evidence,))
    brief = retry_failures.prompt(retry_failures.skipped_criteria(outcome))
    assert "this machine skipped them" in brief
    assert "criterion 1:" in brief
    assert "`test_a_row_is_read_back` was skipped: no PostgreSQL running" in brief
    assert "was not found" not in brief
