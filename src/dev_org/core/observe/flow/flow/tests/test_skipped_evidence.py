"""A skipped test is reported as skipped, never as not found (issue #1647).

A test this machine skips (no PostgreSQL, no gitleaks) has no passing
result. Its verdict line names the skip and pytest's reason, the retry's
brief repeats that line, and the flow diagnosis does not read the attempt
as an engine that stopped early.
"""

from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.model.board.lifecycle import attempt_outcome, criterion_evidence
from dev_org.model.results.junit_results import junit_result_for, results_by_name

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.model.board.lifecycle import AttemptOutcome

_SKIPPED_LINE = "Skipped here: `test_store` was skipped: needs PostgreSQL; CI decides."
_PASSED_LINE = "Checked: `test_works` passed (unchanged on this branch)."


def _junit() -> dict[str, str]:
    """The results of a JUnit report as pytest writes it: one skipped and one passed test."""
    suite = ET.Element("testsuite", name="pytest")
    skipped = ET.SubElement(suite, "testcase", classname="tests.test_db", name="test_store")
    ET.SubElement(skipped, "skipped", type="pytest.skip", message="needs PostgreSQL")
    ET.SubElement(suite, "testcase", classname="tests.test_ok", name="test_works")
    return results_by_name(suite)


def _line(n: int, named: str) -> str:
    results = _junit()
    return criterion_evidence(
        n,
        "works",
        report_present=True,
        named_test=named,
        junit_present=True,
        test_result=junit_result_for(named, results),
        test_changed=False,
        local_checks_passed=True,
    ).evidence


def _outcome() -> AttemptOutcome:
    results = _junit()
    named = ("tests/test_ok.py::test_works", "tests/test_db.py::test_store")
    return attempt_outcome(
        evidence=tuple(
            criterion_evidence(
                n,
                "works",
                report_present=True,
                named_test=name,
                junit_present=True,
                test_result=junit_result_for(name, results),
                test_changed=True,
                local_checks_passed=True,
            )
            for n, name in enumerate(named, start=1)
        )
    )


def test_skipped_passed_and_absent_tests_each_get_their_own_line() -> None:
    """AC1, AC3: a skipped test names pytest's reason; passed and absent keep their lines."""
    assert _line(1, "tests/test_db.py::test_store") == _SKIPPED_LINE
    assert _line(2, "tests/test_ok.py::test_works") == _PASSED_LINE
    assert _line(3, "tests/test_gone.py::test_gone") == "Not met: `test_gone` was not found."
    assert "was not found" not in _line(1, "tests/test_db.py::test_store")


def test_the_retry_brief_repeats_the_skipped_line(tmp_path: Path) -> None:
    """AC2: the kept record of a failed draft carries the skip to the retry's prompt."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, timeout=30)

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True, timeout=30
        )
        return done.stdout

    retry_failures.save(git, "devorg/1647-x", {"results": []}, _outcome())
    brief = retry_failures.prompt(retry_failures.load(git, "devorg/1647-x"))
    assert f"criterion 2: {_SKIPPED_LINE}" in brief
    assert "was not found" not in brief


def test_an_attempt_held_by_a_skipped_test_is_not_an_engine_that_stopped_early() -> None:
    """AC2: ``issue.diagnosed`` reads the skip as a verdict, not ``engine-stops-early``."""
    start = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    unchecked = [{"criterion": 2, "why": _SKIPPED_LINE}]
    began = {"event_type": "delivery.started", "task_id": "t-GH-1647", "attempt_id": "a-1"}
    records: list[dict[str, object]] = [
        {**began, "occurred_at": start.isoformat()},
        {
            "event_type": "delivery.ended",
            "task_id": "t-GH-1647",
            "attempt_id": "a-1",
            "external_id": "GH-1647",
            "occurred_at": (start + timedelta(minutes=3)).isoformat(),
            "payload": {"pr_opened": True, "draft": True, "unchecked_criteria": unchecked},
        },
    ]
    found = diagnose(records, since=start, until=start + timedelta(hours=1))
    kinds = {finding.kind for finding in found.findings}
    assert "engine-stops-early" not in kinds
    # A skipped test is evidence the verdict refused (issue #2521).
    assert "evidence-refused" in kinds
