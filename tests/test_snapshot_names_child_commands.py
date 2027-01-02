"""The report names the commands a test started beside a caught change (DEL-R38, issue #5005)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes
import pytest

if TYPE_CHECKING:
    from collections.abc import Callable


def test_each_child_command_is_recorded_with_its_first_three_words_and_none_kept_after(
    request: pytest.FixtureRequest,
) -> None:
    test = request.node.nodeid
    child_process_starts.take_commands()
    subprocess.run(["sh", "-c", "true", "extra", "words"], check=True)
    subprocess.run([sys.executable, "-c", "pass"], check=True)
    child_process_starts.note("os.system", (b"true one two three",))
    child_process_starts.note("os.spawn", (os.P_WAIT, "/bin/git", ["/bin/git", "status", "-s", "x"], None))
    taken = child_process_starts.take_commands()
    assert f"{test}: sh -c true" in taken
    assert f"{test}: {Path(sys.executable).name} -c pass" in taken
    assert f"{test}: true one two" in taken
    assert f"{test}: git status -s" in taken
    assert child_process_starts.take_commands() == ()


def test_the_folder_guard_takes_the_commands_when_a_test_ends() -> None:
    subprocess.run(["sh", "-c", "true"], check=True)
    guard.judge("a test", {}, {}, ())
    assert child_process_starts.take_commands() == ()


def _judge_report(
    test: str, stand_in: Path, run: list[str] | None, elsewhere: Callable[[], None] | None = None
) -> tuple[str, str]:
    """Run ``run`` (if any) around two snapshots of ``stand_in``; the failure text and the report.

    ``elsewhere`` stands for another test running at the same time, such as
    one on another parallel worker.
    """
    with pytest.MonkeyPatch.context() as patch:
        _own_run_logs(patch, stand_in.parent / "own-run-logs")
        child_process_starts.take_commands()
        child_process_starts.take()
        before = guard.snapshot((str(stand_in),))
        if run:
            subprocess.run(run, check=True)
        if elsewhere:
            elsewhere()
        (stand_in / "settings.toml").write_text("leak\n", encoding="utf-8")
        after = guard.snapshot((str(stand_in),))
        live_state_writes.begin_session()
        try:
            _found, text = guard.judge(test, before, after, ())
            return text, live_state_writes.render()
        finally:
            live_state_writes.begin_session()


def _own_run_logs(patch: pytest.MonkeyPatch, folder: Path) -> None:
    """Point each ``git`` and shell run log that is in use at an empty one of this test's own.

    The parallel workers share one log, so another worker's run would
    otherwise be listed under this test's change.
    """
    folder.mkdir(exist_ok=True)
    for variable in (*git_runs.LOG_VARIABLES, git_runs.JOURNAL_VARIABLE):
        if os.environ.get(variable):
            patch.setenv(variable, str(folder / f"{variable}.log"))
    patch.setattr(git_runs, "_OFFSET", {})


def test_a_shell_script_that_wrote_and_exited_is_listed_under_the_change(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    test = request.node.nodeid
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    script = tmp_path / "write-settings.sh"
    script.write_text(f"#!/bin/sh\necho leak > '{stand_in}/written-by-script'\n", encoding="utf-8")
    _text, report = _judge_report(test, stand_in, ["sh", str(script)])
    lines = report.splitlines()
    change = next(index for index, line in enumerate(lines) if "written-by-script" in line)
    assert lines[change + 1].startswith("      started: ")
    assert "write-settings.sh" in lines[change + 1]
    assert test in lines[change + 1]


def test_a_test_that_starts_no_child_gets_no_extra_line(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    _text, report = _judge_report(request.node.nodeid, stand_in, None)
    assert "snapshot only: 1 changes" in report
    assert "started:" not in report


def test_a_run_another_worker_logs_meanwhile_is_not_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Every parallel worker logs its shell runs to the one shared journal."""
    shared = tmp_path / "shared.sh.log"
    shared.touch()
    monkeypatch.setenv(git_runs.JOURNAL_VARIABLE, str(shared))
    monkeypatch.setattr(git_runs, "_OFFSET", {})
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()

    def another_worker_runs_sh() -> None:
        now = time.time_ns()
        with shared.open("a", encoding="utf-8") as log:
            log.write(f"tests/test_other.py::test_other\t/\t/\t-c true\t{now - 1000}\t{now}\n")

    _text, report = _judge_report(request.node.nodeid, stand_in, None, another_worker_runs_sh)
    assert "snapshot only: 1 changes" in report
    assert "started:" not in report


def test_a_raising_recorder_never_fails_the_test(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(child_process_starts, "_record", broken)
    child_process_starts.take_commands()
    subprocess.run(["sh", "-c", "true"], check=True)
    assert child_process_starts.take_commands() == ()
