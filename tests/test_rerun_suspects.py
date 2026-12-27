"""Rerunning each suspect alone names the test that changed a folder (DEL-R38, issue #5053)."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import time
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import rerun_suspects

if TYPE_CHECKING:
    from pathlib import Path

_SCRIPT = pathlib.Path(__file__).parent.parent / "scripts" / "rerun_suspects.py"

#: Two fake suspects: one writes into the watched folder, the other only reads it.
_SUSPECTS = """
import pathlib

WATCHED = pathlib.Path({watched!r})


def test_writer():
    (WATCHED / "written.json").write_text("{{}}")


def test_reader():
    assert WATCHED.is_dir()
"""

#: A fake suspect that writes where its home and dev-org folders point.
_HOME_TELLER = """
import os, pathlib


def test_tell_home():
    names = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "DEVORG_CONFIG_DIR")
    lines = [os.environ.get(name, "") for name in names]
    pathlib.Path({out!r}).write_text("\\n".join(lines))
"""

#: A fake suspect that never ends on its own.
_SLEEPER = """
import time


def test_sleeps():
    time.sleep(60)
"""


def _run_script(cwd: Path, *args: str) -> str:
    """Run the script as a person would, from ``cwd``, and return what it printed."""
    command = [sys.executable, str(_SCRIPT), *args]
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True, timeout=120)
    return done.stdout


def test_only_the_suspect_that_writes_is_named(tmp_path: Path) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    (tmp_path / "test_fake.py").write_text(_SUSPECTS.format(watched=str(watched)), encoding="utf-8")
    writer, reader = "test_fake.py::test_writer", "test_fake.py::test_reader"
    lines = _run_script(tmp_path, str(watched), reader, writer).splitlines()
    assert lines == [
        f"{reader}: did not change {watched}",
        f"{writer}: changed {watched}",
        f"changed by: {writer}",
    ]


def test_no_writer_says_not_reproduced(tmp_path: Path) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    (tmp_path / "test_fake.py").write_text(_SUSPECTS.format(watched=str(watched)), encoding="utf-8")
    lines = _run_script(tmp_path, str(watched), "test_fake.py::test_reader").splitlines()
    assert lines[-1] == rerun_suspects.NOT_REPRODUCED


def test_each_rerun_gets_a_throwaway_home_and_dev_org_folders(tmp_path: Path) -> None:
    out = tmp_path / "seen.txt"
    (tmp_path / "test_fake.py").write_text(_HOME_TELLER.format(out=str(out)), encoding="utf-8")
    _run_script(tmp_path, str(tmp_path / "watched"), "test_fake.py::test_tell_home")
    seen = out.read_text(encoding="utf-8").splitlines()
    assert len(seen) == 4
    assert all("rerun-suspect-" in folder for folder in seen)
    assert not any(folder.startswith(str(tmp_path)) for folder in seen)


def test_a_rerun_is_stopped_at_its_time_limit(tmp_path: Path) -> None:
    (tmp_path / "test_fake.py").write_text(_SLEEPER, encoding="utf-8")
    started = time.monotonic()
    output = _run_script(tmp_path, str(tmp_path / "watched"), "test_fake.py::test_sleeps", "--timeout", "2")
    assert time.monotonic() - started < 30
    assert "test_fake.py::test_sleeps: stopped after 2 seconds" in output
    assert rerun_suspects.DEFAULT_TIMEOUT == 120
