"""Replaying a session report's suspects alone names the test that wrote (DEL-R38, issue #5056)."""

from __future__ import annotations

import pathlib
import subprocess
import sys
from datetime import date
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import live_state_writes
import replay_suspects

if TYPE_CHECKING:
    from pathlib import Path

_SCRIPT = pathlib.Path(__file__).parent.parent / "scripts" / "replay_suspects.py"

#: Three fake suspects: two write into the watched folder when told to, one only reads it.
_SUSPECTS = """
import pathlib

WATCHED = pathlib.Path({watched!r})


def test_writer():
    (WATCHED / "written.json").write_text("{{}}")


def test_second_writer():
    if {two_writers!r}:
        (WATCHED / "second.json").write_text("{{}}")


def test_reader():
    assert WATCHED.is_dir()
"""

_TESTS = ("test_fake.py::test_reader", "test_fake.py::test_second_writer", "test_fake.py::test_writer")


def _report(tmp_path: Path, watched: Path, *, two_writers: bool) -> Path:
    """A session report, drawn by the real renderer, with one snapshot-only change and three suspects."""
    (tmp_path / "test_fake.py").write_text(
        _SUSPECTS.format(watched=str(watched), two_writers=two_writers), encoding="utf-8"
    )
    live_state_writes.begin_session()
    live_state_writes.record_outside("modified", str(watched), None, candidates=_TESTS)
    report = tmp_path / "report.txt"
    report.write_text(live_state_writes.render(date(2026, 12, 27)), encoding="utf-8")
    live_state_writes.begin_session()
    return report


def _run_script(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run the script as a person would, from ``cwd``."""
    command = [sys.executable, str(_SCRIPT), *args]
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=check, timeout=300)


def _watched(tmp_path: Path) -> Path:
    """The folder the fake suspects write into."""
    watched = tmp_path / "watched"
    watched.mkdir()
    return watched


def test_the_single_suspect_that_writes_is_named(tmp_path: Path) -> None:
    watched = _watched(tmp_path)
    report = _report(tmp_path, watched, two_writers=False)
    lines = _run_script(tmp_path, str(report), "--home", str(tmp_path / "root")).stdout.splitlines()
    assert lines == [f"{watched}: written by test_fake.py::test_writer"]


def test_several_writers_are_said_in_one_line_naming_no_test(tmp_path: Path) -> None:
    watched = _watched(tmp_path)
    report = _report(tmp_path, watched, two_writers=True)
    lines = _run_script(tmp_path, str(report)).stdout.splitlines()
    assert lines == [f"{watched}: 2 suspects changed it when run alone, so no test is named"]


def test_no_writer_is_said_in_one_line_naming_no_test() -> None:
    line = replay_suspects.verdict("/watched", [])
    assert line == "/watched: no suspect changed it when run alone, so no test is named"
    assert "test_" not in line


def test_it_refuses_to_start_in_the_operators_own_home(tmp_path: Path) -> None:
    watched = _watched(tmp_path)
    report = _report(tmp_path, watched, two_writers=False)
    home = replay_suspects.operator_home()
    done = _run_script(tmp_path, str(report), "--home", str(home), check=False)
    assert done.returncode == 2
    assert done.stdout.strip() == f"refused: {home} is or holds the operator's home folder"
    assert not (watched / "written.json").exists()


def test_it_refuses_a_dev_org_folder_or_a_folder_holding_the_home() -> None:
    state = replay_suspects.operator_home() / ".local" / "state" / "dev-org"
    assert replay_suspects.refusal(state).startswith("refused:")
    assert replay_suspects.refusal(state.parent).startswith("refused:")
    assert replay_suspects.refusal(pathlib.Path("/")).startswith("refused:")
    assert replay_suspects.refusal(state / "work" / "attempt") == ""
