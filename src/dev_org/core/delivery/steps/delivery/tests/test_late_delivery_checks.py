"""A late delivery leaves its general checks to CI, as skipped, never passed (issue #3265)."""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks import checks_handback
from dev_org.core.delivery.steps.delivery import late_checks
from dev_org.core.delivery.steps.delivery.attempt import _a_check_failed
from dev_org.core.delivery.steps.delivery.checks import ChecksMixin
from dev_org.core.delivery.steps.delivery.pr_body import _checked_text, _checks_passed
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.core.delivery.steps.delivery.tried import FIRST_LINES
from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.model.results import junit_results
from dev_org.model.results.junit_results import JUNIT_FAILED

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

    import pytest


class _Checks(ChecksMixin):
    """The checks alone, with a runner that records each command it is asked to run."""

    def __init__(self, folder: pathlib.Path, commands: tuple[str, ...], *, slow_try: bool = False) -> None:
        self.folder = folder
        self.verify_commands = commands
        self.verify_budget_s = 60
        self.scratch_root = None
        self.gateway = None
        self.ran: list[str] = []
        self.timeouts: list[float | None] = []
        self.slow_try = slow_try
        self.check_runner = self._record

    def _record(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env
        self.ran.append(command)
        self.timeouts.append(timeout)
        if self.slow_try and command == "try-it":
            raise subprocess.TimeoutExpired(command, timeout or 0)
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    def _git(self, *args: str) -> str:
        del args
        return ""

    def _emit(self, record: dict[str, object]) -> None:
        del record

    def _active_dir(self) -> pathlib.Path:
        return self.folder

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        del external_id

    def run(self, *, late: float | None, ends_at: float | None = None) -> dict[str, object]:
        """Run the checks the way a delivery does, with the issue's try command."""
        self._late_at = late
        self._ends_at = ends_at
        return self._verify(branch="devorg/1-x", try_it="try-it")


def _past() -> float:
    return time.monotonic() - 1


def test_a_late_delivery_shows_its_skipped_checks_as_skipped(tmp_path: pathlib.Path) -> None:
    checks = _Checks(tmp_path, ("lint", "tests"))

    verification = checks.run(late=_past())

    results = verification["results"]
    assert isinstance(results, list)
    general = [item for item in results if FIRST_LINES not in item]
    assert [item["command"] for item in general] == ["lint", "tests"]
    assert all(item["skipped"] and item["passed"] is False for item in general)
    assert "lint" not in checks.ran
    assert not _checks_passed(verification)  # no reader of passed sees green
    assert not checks_handback.failed_gates(verification)  # nothing to hand back
    assert not _a_check_failed(verification)  # skipped is not a failure either
    text = _checked_text(verification, "abcdef1234")
    assert "`lint`: skipped, not run because the delivery was late; CI's run decides." in text
    assert "passed" not in text.split("Tried")[0]


def test_a_late_delivery_still_runs_its_try_command(tmp_path: pathlib.Path) -> None:
    checks = _Checks(tmp_path, ("lint",))

    verification = checks.run(late=_past())

    assert checks.ran == ["try-it"]
    results = verification["results"]
    assert isinstance(results, list)
    assert results[-1]["passed"] is True


def test_a_try_command_out_of_time_says_not_tried_and_blocks_merge(tmp_path: pathlib.Path) -> None:
    checks = _Checks(tmp_path, ("lint",), slow_try=True)

    verification = checks.run(late=_past())

    assert _a_check_failed(verification)  # a failed check keeps the PR a draft
    assert "not tried, because it did not finish in time" in _checked_text(verification, "abcdef1234")


def test_an_early_delivery_runs_every_check(tmp_path: pathlib.Path) -> None:
    checks = _Checks(tmp_path, ("lint", "tests"))

    checks.run(late=time.monotonic() + 3600)

    assert checks.ran == ["lint", "tests", "try-it"]


def test_late_is_twenty_of_thirty_minutes() -> None:
    assert late_checks.late_at(100.0, 30 * 60) == 100.0 + 20 * 60


def _repo(folder: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, like the delivery tests use."""
    folder.mkdir()
    for args in (
        ("init", "-b", "main"),
        ("config", "user.email", "test@dev-org.local"),
        ("config", "user.name", "dev-org test"),
    ):
        subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True)
    (folder / "docs").mkdir()
    (folder / "docs" / "README.md").write_text("Docs root.\n")
    subprocess.run(["git", "add", "."], cwd=folder, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=folder, check=True, capture_output=True)
    return folder


def test_a_whole_late_delivery_opens_its_pr_with_the_check_skipped(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real delivery sets the late time itself; at share 0 it is late at once."""
    monkeypatch.setattr(late_checks, "LATE_SHARE", 0)
    marker = tmp_path / "ran.txt"
    runner, git = _make_runner(_repo(tmp_path / "repo"), verify_commands=(f"touch {marker}",))

    runner.deliver(external_id="GH-77")

    assert not marker.exists()  # the general check never started
    body = next(iter(git.bodies.values()))
    assert "skipped, not run because the delivery was late; CI's run decides." in body
    assert "was not checked locally" in body  # the pull request says so (issue #5121)


def test_a_late_try_command_stops_when_the_delivery_time_is_up(tmp_path: pathlib.Path) -> None:
    checks = _Checks(tmp_path, ())

    checks.run(late=_past(), ends_at=time.monotonic() + 5)  # five seconds of budget left

    assert checks.ran == ["try-it"]
    assert checks.timeouts[0] is not None
    assert checks.timeouts[0] <= 5  # not the whole 60-second check budget


_EARLIER_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" failures="1" tests="1">
<testcase classname="dev_org.core.observe.quality.quality.tests.test_quality_ratchet" name="test_no_module_grows" time="0.1">
<failure message="AssertionError: grew">trace</failure></testcase>
</testsuite></testsuites>
"""


def test_a_rerun_that_did_not_run_says_the_head_was_not_checked_locally(tmp_path: pathlib.Path) -> None:
    """PR #5118: the skipped re-run named the first run's failing tests from the old JUnit file."""
    (tmp_path / ".devorg").mkdir()
    (tmp_path / ".devorg" / "junit.xml").write_text(_EARLIER_JUNIT, encoding="utf-8")
    checks = _Checks(tmp_path, ("lint", "tests"))

    verification = checks.run(late=_past())

    assert verification[junit_results.HEAD_NOT_CHECKED] is True
    assert JUNIT_FAILED not in verification  # the earlier run's file is not this head's result
    outcome = attempt_outcome(evidence=(), checks_failed=_a_check_failed(verification))
    facts = draft_body.ended_facts(verification, outcome)
    assert facts["failing_tests"] == []
    assert facts["head_checked_locally"] is False
    text = _checked_text(verification, "401e1f8d2abc")
    assert "The pushed head 401e1f8 was not checked locally" in text
    assert "test_no_module_grows" not in text


def test_a_run_whose_checks_ran_reads_its_junit_file_and_says_nothing_of_an_unchecked_head(
    tmp_path: pathlib.Path,
) -> None:
    (tmp_path / ".devorg").mkdir()
    (tmp_path / ".devorg" / "junit.xml").write_text(_EARLIER_JUNIT, encoding="utf-8")
    checks = _Checks(tmp_path, ("lint", "tests"))

    verification = checks.run(late=time.monotonic() + 3600)

    assert junit_results.HEAD_NOT_CHECKED not in verification
    assert JUNIT_FAILED in verification
    assert draft_body.ended_facts(verification, attempt_outcome(evidence=()))["head_checked_locally"] is True
    assert "not checked locally" not in _checked_text(verification, "401e1f8d2abc")


_RUFF_FAULT = "src/dev_org/foundation/archive/backlog/tests/test_backlog_close.py:18:8: F401 [*] `dev_org.service.loop.service` imported but unused"


class _FailingLint(_Checks):
    """The checks, with a lint gate that fails on one unused import, as on PR #5118."""

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__(folder, ("lint", "tests"))
        self.lint_commands = ("lint-gate",)

    def _record(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        done = super()._record(command, cwd=cwd, env=env, timeout=timeout)
        if command == "lint-gate":
            return subprocess.CompletedProcess(command, 1, f"{_RUFF_FAULT}\n", "")
        return done


def test_a_late_delivery_still_runs_its_lint_gate_and_records_it_as_run(tmp_path: pathlib.Path) -> None:
    checks = _FailingLint(tmp_path)

    verification = checks.run(late=_past())

    assert checks.ran == ["lint-gate", "try-it"]  # the slow general checks stay skipped
    results = verification["results"]
    assert isinstance(results, list)
    lint = next(item for item in results if item["command"] == "lint-gate")
    assert not late_checks.is_skipped(lint)
    assert lint["passed"] is False
    assert junit_results.HEAD_NOT_CHECKED not in verification


def test_a_late_failing_lint_opens_a_draft_naming_the_rule_and_file(tmp_path: pathlib.Path) -> None:
    checks = _FailingLint(tmp_path)

    verification = checks.run(late=_past())

    assert _a_check_failed(verification)  # a failed check keeps the pull request a draft
    text = _checked_text(verification, "acba5d7580a1")
    assert "F401" in text
    assert "src/dev_org/foundation/archive/backlog/tests/test_backlog_close.py:18" in text


def test_an_early_delivery_does_not_run_the_lint_gate_twice(tmp_path: pathlib.Path) -> None:
    checks = _FailingLint(tmp_path)

    checks.run(late=time.monotonic() + 3600)

    assert checks.ran == ["lint", "tests", "try-it"]
