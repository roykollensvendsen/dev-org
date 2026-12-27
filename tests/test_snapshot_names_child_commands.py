"""The report names the commands a test started beside a caught change (DEL-R38, issue #5005)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import live_state_writes

if TYPE_CHECKING:
    import pytest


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


def _judge_report(test: str, stand_in: Path, run: list[str] | None) -> tuple[str, str]:
    """Run ``run`` (if any) around two snapshots of ``stand_in``; the failure text and the report."""
    child_process_starts.take_commands()
    child_process_starts.take()
    before = guard.snapshot((str(stand_in),))
    if run:
        subprocess.run(run, check=True)
    (stand_in / "settings.toml").write_text("leak\n", encoding="utf-8")
    after = guard.snapshot((str(stand_in),))
    live_state_writes.begin_session()
    try:
        _found, text = guard.judge(test, before, after, ())
        return text, live_state_writes.render()
    finally:
        live_state_writes.begin_session()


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


def test_a_raising_recorder_never_fails_the_test(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(child_process_starts, "_record", broken)
    child_process_starts.take_commands()
    subprocess.run(["sh", "-c", "true"], check=True)
    assert child_process_starts.take_commands() == ()
