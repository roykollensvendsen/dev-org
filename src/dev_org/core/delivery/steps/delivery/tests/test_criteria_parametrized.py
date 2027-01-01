"""A criterion that names a parametrized test counts one run per value (t-GH-976).

A parametrized test runs once per value and the local checks' JUnit file
stores each run under the bare name plus the value in brackets (``name[0]``,
``name[1]``). The engine's report names only the bare test, so an exact
lookup misses every run and dev-org writes "was not found" even though the
test passed -- on 15 December a delivered issue became a draft for only that
reason. These tests pin the rule: every run passing counts as met, any run
failing counts as failed, and a non-parametrized test is still found exactly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    CriteriaBoard,
    EvidenceEngine,
    FakeGateway,
    FakeGit,
    _git,
    _junit,
)

if TYPE_CHECKING:
    import pathlib


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


def _junit_runs(test_name: str, *, outcomes: tuple[str, ...]) -> str:
    """JUnit XML with one ``<testcase>`` per run of a parametrized test.

    Each run is named exactly as the checks write it -- the bare name plus
    the value in brackets (``name[0]``, ``name[1]``). A run whose outcome is
    ``failed`` carries a ``<failure>`` child; any other outcome is a pass.
    """
    cases: list[str] = []
    for index, outcome in enumerate(outcomes):
        failure = '<failure message="red"/>' if outcome == "failed" else ""
        cases.append(
            f'<testcase classname="tests.test_evidence" name="{test_name}[{index}]">{failure}</testcase>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<testsuites><testsuite name="tests">' + "".join(cases) + "</testsuite></testsuites>"
    )


def _parametrized_runner(
    workspace: pathlib.Path,
    *,
    report: dict[str, str],
    junit: str,
) -> tuple[DeliveryRunner, FakeGit]:
    """A runner whose engine commits a test and leaves the given JUnit."""
    git = FakeGit()
    board = CriteriaBoard(body="## Acceptance criteria\n- [ ] the evidence test passes\n")
    gateway = FakeGateway(board=board, git=git)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=EvidenceEngine(report=report, junit=junit),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )
    return runner, git


def test_a_bare_test_name_is_found_exactly(workspace: pathlib.Path) -> None:
    """A non-parametrized test still matches its one JUnit run by name.

    The change must not disturb the ordinary path: a test that runs exactly
    once keeps its old ``Checked:`` verdict when dev-org saw it pass.
    """
    runner, git = _parametrized_runner(
        workspace,
        report={"1": "tests/test_evidence.py::test_evidence_passes"},
        junit=_junit("test_evidence_passes", passed=True),
    )

    result = runner.deliver(external_id="GH-77")

    body = git.bodies[str(result["branch"])]
    assert result["complete"] is True
    assert "- [x] 1. the evidence test passes" in body
    assert "Checked: `test_evidence_passes` passed." in body


def test_a_parametrized_test_that_passed_in_every_run_is_checked(workspace: pathlib.Path) -> None:
    """Every run passing counts the criterion met, once per value.

    The report names the bare test, whose four JUnit runs (``[0]`` to
    ``[3]``) all passed; dev-org must say ``Checked:`` and tick the box
    instead of writing "was not found".
    """
    runner, git = _parametrized_runner(
        workspace,
        report={"1": "tests/test_evidence.py::test_evidence_passes"},
        junit=_junit_runs("test_evidence_passes", outcomes=("passed", "passed", "passed", "passed")),
    )

    result = runner.deliver(external_id="GH-77")

    body = git.bodies[str(result["branch"])]
    assert result["complete"] is True
    assert "- [x] 1. the evidence test passes" in body
    assert "Checked: `test_evidence_passes` passed." in body


def test_a_parametrized_test_with_any_failed_run_is_not_met(workspace: pathlib.Path) -> None:
    """A single failed run among the values counts the criterion failed.

    Three runs passed and one failed, so the criterion must read
    ``Not met`` -- the passed runs must not hide the one that is still red.
    """
    runner, git = _parametrized_runner(
        workspace,
        report={"1": "tests/test_evidence.py::test_evidence_passes"},
        junit=_junit_runs("test_evidence_passes", outcomes=("passed", "failed", "passed", "passed")),
    )

    result = runner.deliver(external_id="GH-77")

    body = git.bodies[str(result["branch"])]
    assert result["complete"] is False
    assert result["outcome"] == "failed"
    assert "- [ ] 1. the evidence test passes" in body
    assert "Not met: `test_evidence_passes` failed." in body
