"""A redelivery runs the tests its pull request is red on in CI (issue #5501).

On 28.12 PR #5472 failed CI four times on one test that the changed files
never selected, so each redelivery passed its local checks and pushed again.
These tests replay that case through the delivery's own checks.
"""

from __future__ import annotations

import argparse
import json
import operator
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.module_tests import CHOSEN_TESTS_ENV
from dev_org.core.delivery.steps.delivery import red_tests
from dev_org.core.delivery.steps.delivery.attempt import _a_check_failed
from dev_org.core.delivery.steps.delivery.checks import CHECKS_MEASURED_EVENT, RED_TESTS, ChecksMixin
from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.lifecycle import attempt_outcome
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run as attempt_run
from dev_org.service.delivery.delivery_wiring import red_tests as read_red_tests

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

    import pytest

RED = "tests/test_board_loop_setup.py::test_the_loop_sets_no_starting_value_beside_the_new_file"
RED_FILE = "tests/test_board_loop_setup.py"
CHANGED = "tests/test_changed_here.py"

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="1" failures="1">
<testcase classname="tests.test_board_loop_setup"
 name="test_the_loop_sets_no_starting_value_beside_the_new_file">
<failure message="AssertionError: assert {'_clock'} == {'_lanes'}">AssertionError</failure>
</testcase></testsuite></testsuites>
"""


def _line(event: str, payload: dict[str, object]) -> str:
    return json.dumps({"event_type": event, "source": "dev-org-loop", "payload": payload})


def _trace(folder: pathlib.Path) -> pathlib.Path:
    """The 28.12 trace: an older red run on another test, then the newest naming the red one."""
    trace = folder / "follow.jsonl"
    lines = [
        _line("ci.rerun", {"pr": "5472", "tests": ["tests/test_old.py::test_gone"]}),
        _line("ci.rerun", {"pr": "5499", "tests": ["tests/test_other.py::test_x"]}),
        _line("ci.failed_again", {"pr": "5472", "tests": [RED, "tests/test_cut.py::test_y[dev-org"]}),
        "not json",
    ]
    trace.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return trace


class _Checks(ChecksMixin):
    """The checks alone, continuing PR #5472, with a runner where the red test still fails."""

    def __init__(
        self, folder: pathlib.Path, trace: pathlib.Path, *, fixed: bool = False, pr: str | None = "5472"
    ) -> None:
        self.folder = folder
        self.verify_commands = ("dev-org check",)
        self.verify_budget_s = 60
        self.engine_budget_s = 1800
        self.last_check_time_s = None
        self.scratch_root = None
        self.gateway = None
        self.chosen: list[str] = []
        self.emitted: list[dict[str, object]] = []
        self.fixed = fixed
        self._continued_pr = pr
        self.red_tests_of = lambda pr: read_red_tests(trace, pr)
        self.check_runner = self._check

    def _check(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, timeout
        self.chosen = env[CHOSEN_TESTS_ENV].split()
        if self.fixed or RED_FILE not in self.chosen:
            return subprocess.CompletedProcess(command, 0, "passed\n", "")
        (self.folder / ".devorg").mkdir(exist_ok=True)
        (self.folder / ".devorg" / "junit.xml").write_text(_JUNIT, encoding="utf-8")
        return subprocess.CompletedProcess(command, 1, f"FAILED {RED} - AssertionError\n", "")

    def _git(self, *args: str) -> str:
        return CHANGED if args[:1] == ("diff",) else ""

    def _emit(self, record: dict[str, object]) -> None:
        self.emitted.append(record)

    def _active_dir(self) -> pathlib.Path:
        return self.folder

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        del external_id

    def deliver(self) -> dict[str, object]:
        """Choose the tests before the engine, as a delivery does, then run the checks on its branch."""
        self._expect_tests(branch="devorg/5465-x", expected_files=[CHANGED])
        return self._verify(branch="devorg/5465-x")

    def expected(self) -> tuple[str, ...]:
        return self._expected_tests

    def measured(self, verification: dict[str, object]) -> dict[str, object]:
        """The payload of the ``delivery.checks_measured`` record these checks write."""
        task = type("T", (), {"id": "t-GH-5465"})()
        attempt = type("A", (), {"id": "a-1"})()
        self._record_checks_measured(
            task=task, attempt=attempt, external_id="GH-5465", verification=verification
        )
        [record] = [item for item in self.emitted if item["event_type"] == CHECKS_MEASURED_EVENT]
        payload = record["payload"]
        assert isinstance(payload, dict)
        return payload


def _project(folder: pathlib.Path) -> pathlib.Path:
    root = folder / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "src" / "dev_org").mkdir(parents=True)
    (root / "src" / "dev_org" / "used.py").write_text("", encoding="utf-8")
    for name in (RED_FILE, CHANGED, "tests/test_cut.py"):
        # Each test imports the source, so the import rule chooses only the changed one.
        (root / name).write_text("from dev_org import used\n\n\ndef test_it():\n    pass\n", encoding="utf-8")
    return root


def test_the_newest_red_event_for_the_pull_request_names_its_tests(tmp_path: pathlib.Path) -> None:
    trace = _trace(tmp_path)

    assert read_red_tests(trace, "5472") == (RED, "tests/test_cut.py::test_y[dev-org")
    assert read_red_tests(trace, "5499") == ("tests/test_other.py::test_x",)
    assert read_red_tests(trace, "1") == ()
    assert read_red_tests(tmp_path / "missing.jsonl", "5472") == ()


def test_a_ci_red_event_names_its_tests_in_the_failed_lines_of_its_reasons() -> None:
    line = _line(
        "delivery.ci_red",
        {"pr": "5496", "reasons": {"checks (3.14, 3)": [f"FAILED {RED} - x"]}},
    )

    assert red_tests.red_tests_from([line], "5496") == (RED,)


def test_a_redelivery_runs_the_red_test_and_ends_a_draft_while_it_fails(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    checks = _Checks(root, _trace(tmp_path))

    verification = checks.deliver()

    assert RED_FILE in checks.expected()  # the engine's budget keeps the red test's time
    assert checks.chosen == sorted([CHANGED, RED_FILE, "tests/test_cut.py"])
    payload = checks.measured(verification)
    assert payload["tests"] == sorted([CHANGED, RED_FILE, "tests/test_cut.py"])
    assert payload[RED_TESTS] == [RED, "tests/test_cut.py::test_y[dev-org"]
    assert _a_check_failed(verification)
    assert attempt_outcome(checks_failed=_a_check_failed(verification)).draft  # never pushed as ready
    assert draft_body.checks_failure(verification)["failing_tests"] == [RED]


def test_a_redelivery_that_mends_the_red_test_passes(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    checks = _Checks(root, _trace(tmp_path), fixed=True)

    verification = checks.deliver()

    assert RED_FILE in checks.chosen
    assert not _a_check_failed(verification)


def test_a_first_delivery_runs_only_the_tests_its_change_chose(tmp_path: pathlib.Path) -> None:
    root = _project(tmp_path)
    checks = _Checks(root, _trace(tmp_path), pr=None)

    checks.deliver()

    assert checks.chosen == [CHANGED]


def test_a_real_delivery_runner_reads_the_red_tests_from_the_loops_trace(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner as ``dev-org deliver`` builds it reads the red tests from the loop's own trace."""
    settings = tmp_path / "settings"
    settings.mkdir()
    _trace(tmp_path).rename(settings / "follow.jsonl")
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(settings))
    monkeypatch.setattr(delivery_wiring, "CONFIG_DIR", settings)
    monkeypatch.setattr(delivery_wiring, "DELIVERY_VERIFY_COMMAND", "true")
    run = operator.attrgetter("_Run")(attempt_run)(
        seams=delivery_wiring,
        args=argparse.Namespace(repo="owner/repo"),
        external_id="GH-5465",
        delivered=None,
        workspace=tmp_path / "checkout",
    )
    runner = operator.attrgetter("_runner")(attempt_run)(run, None, None, None)  # the seam under test

    assert runner.red_tests_of("5472")[0] == RED
