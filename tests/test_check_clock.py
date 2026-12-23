"""The local checks record their load and give way to CI late in a delivery (issue #3211)."""

from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.core.delivery import check_clock
from dev_org.core.delivery.checks import ChecksMixin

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

    def check_runner(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, timeout
        self.ran.append(command)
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


def test_the_cutoff_is_twenty_of_thirty_minutes() -> None:
    assert check_clock.checks_deadline(100.0, 1800) == 1300.0
