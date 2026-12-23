"""The local checks record their load and give way to CI late in a delivery (issue #3211)."""

from __future__ import annotations

import os
import subprocess
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.cli_errors import CliError
from dev_org.commands import check
from dev_org.core.delivery import check_clock
from dev_org.core.delivery.checks import CHECKS_MEASURED_EVENT, ChecksMixin

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping


class _Runner(ChecksMixin):
    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        self.ran: list[str] = []
        self.verify_commands = ("lint", "tests")
        self.verify_budget_s = 60
        self.scratch_root = None
        self.records: list[dict[str, object]] = []
        self.timeouts: list[float | None] = []

    def check_runner(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del env, timeout
        self.ran.append(command)
        if command == "tests":  # as dev-org check does, it keeps its own steps' seconds
            check_clock.write_steps(
                cwd, [{"step": "lint", "elapsed_s": 3.0}, {"step": "tests", "elapsed_s": 9.0}]
            )
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    def _git(self, *args: str) -> str:
        del args
        return ""

    def _emit(self, record: dict[str, object]) -> None:
        self.records.append(record)

    def _active_dir(self) -> pathlib.Path:
        return self.root

    def _end_leftover_processes_in_folder(self, external_id: str) -> None:
        del external_id

    def verify(self, deadline: float | None = None) -> dict[str, object]:
        return self._verify(branch="b", deadline=deadline)

    def record(self, verification: dict[str, object]) -> None:
        ids: Any = SimpleNamespace(id="x")
        self._record_checks_measured(task=ids, attempt=ids, external_id="GH-1", verification=verification)


def test_each_step_carries_its_time_and_the_machine_load(tmp_path: pathlib.Path) -> None:
    runner = _Runner(tmp_path)
    verification = runner.verify()
    steps = check_clock.steps_of(verification["results"])  # type: ignore[arg-type]
    assert [step["command"] for step in steps] == ["lint", "tests"]
    assert all(isinstance(step["elapsed_s"], int) for step in steps)
    assert all(step["load"] is None or "load_1m" in step["load"] for step in steps)  # type: ignore[operator]


def test_a_delivery_past_its_cutoff_skips_the_checks_and_stays_green(tmp_path: pathlib.Path) -> None:
    runner = _Runner(tmp_path)
    deadline = check_clock.checks_deadline(time.monotonic() - 1201, 1800)
    verification = runner.verify(deadline)
    assert runner.ran == []
    assert all(item["passed"] and item["skipped"] for item in verification["results"])  # type: ignore[attr-defined]


class _SlowTests(_Runner):
    """The test run outlasts whatever time it is given, as under a loaded machine."""

    def check_runner(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        self.timeouts.append(timeout)
        if command == "tests":
            raise subprocess.TimeoutExpired(command, timeout or 0)
        return super().check_runner(command, cwd=cwd, env=env, timeout=timeout)


def test_a_check_still_running_at_the_cutoff_ends_there_and_stays_green(tmp_path: pathlib.Path) -> None:
    runner = _SlowTests(tmp_path)
    deadline = time.monotonic() + 30  # thirty seconds before the 20-minute line, budget 60
    results: Any = runner.verify(deadline)["results"]
    lint, tests = results
    assert lint["passed"]
    assert not lint.get("skipped")
    assert tests["passed"]
    assert tests["skipped"]
    assert "timeout" not in tests
    assert max(timeout or 0 for timeout in runner.timeouts) <= 30


def test_the_cutoff_is_twenty_of_thirty_minutes() -> None:
    assert check_clock.checks_deadline(100.0, 1800) == 1300.0


def test_the_trace_splits_each_check_by_step_beside_the_machine_load(tmp_path: pathlib.Path) -> None:
    runner = _Runner(tmp_path)
    runner.record(runner.verify())
    (record,) = [item for item in runner.records if item["event_type"] == CHECKS_MEASURED_EVENT]
    lint, tests = record["payload"]["steps"]  # type: ignore[index]
    assert lint["steps"] is None
    assert [step["step"] for step in tests["steps"]] == ["lint", "tests"]
    assert tests["load"] is None or tests["load"]["cpus"] > 0
    assert not (tmp_path / check_clock.STEPS_FILE).exists()


def test_the_check_command_keeps_each_gate_s_seconds_even_when_one_fails(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(CliError):
        check.run_gates(["true ruff", "true mypy", "false pytest"], dict(os.environ))
    steps = check_clock.taken_steps(tmp_path)
    assert [step["step"] for step in steps or []] == ["lint", "types", "tests"]
    assert all(isinstance(step["elapsed_s"], float) for step in steps or [])
