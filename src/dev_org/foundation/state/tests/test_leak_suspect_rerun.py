"""A leak's report gives the command that reruns each suspect alone (DEL-R38, issue #5202)."""

from __future__ import annotations

import os
import pathlib
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

import live_state_writes as writes
import pytest

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

#: The suite's own folder, whose helpers the seeded project loads.
_TESTS = pathlib.Path(__file__).resolve().parents[5] / "tests"

#: A seeded project whose only plugin is the suite's folder guard.
_CONFTEST = 'pytest_plugins = ["_live_folders_guard"]\n'

#: Two suspects: one writes the watched folder through a shell, the other only reads it.
_SUSPECTS = """
import os, pathlib, subprocess


def test_writer():
    subprocess.run(["sh", "-c", 'touch "$DEVORG_STATE_DIR/leak.json"'], check=True)


def test_reader():
    assert pathlib.Path(os.environ["DEVORG_STATE_DIR"]).is_dir()
"""

_PAIR = ("test_seeded.py::test_reader", "test_seeded.py::test_writer")


@pytest.fixture(autouse=True)
def _fresh_records() -> Iterator[None]:
    """Each test drives the report from empty records and clears its stand-ins after."""
    writes.begin_session()
    yield
    writes.begin_session()


def _alone_lines(report: str) -> list[str]:
    """The indented command lines right under the heading, wrapped as the report prints them."""
    lines = report.splitlines()
    if writes.ALONE_HEADING not in lines:
        return []
    after = lines[lines.index(writes.ALONE_HEADING) + 1 :]
    end = next((i for i, line in enumerate(after) if not line.startswith("        ")), len(after))
    return after[:end]


def _alone_commands(report: str) -> list[list[str]]:
    """Every command under the heading, joined from its wrapped lines and split as a shell would."""
    joined = " ".join(line.removesuffix("\\") for line in _alone_lines(report))
    parts = joined.split(writes.ALONE_COMMAND)[1:]
    return [[*writes.ALONE_COMMAND.split(), *shlex.split(part)] for part in parts]


def test_each_suspect_gets_its_own_command_under_the_change() -> None:
    writes.record_outside("created", "/home/op/.config/dev-org/x.json", None, suspects=_PAIR)
    report = writes.render()
    lines = report.splitlines()
    change = next(i for i, line in enumerate(lines) if "/home/op/.config/dev-org/x.json" in line)
    assert lines.index(writes.ALONE_HEADING) > change
    tails = [command[len(writes.ALONE_COMMAND.split()) :] for command in _alone_commands(report)]
    assert tails == [[name] for name in sorted(_PAIR)]
    assert all(len(line) <= 80 for line in _alone_lines(report))


def _seeded_env(tmp_path: Path) -> dict[str, str]:
    """The environment of a seeded run: its dev-org folders are throwaway ones the guard watches."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "DEVORG_"))}
    for name, env_name in (("state", forms.STATE_DIR_ENV), ("config", forms.CONFIG_DIR_ENV)):
        (tmp_path / name).mkdir()
        env[env_name] = str(tmp_path / name)
    env["PYTHONPATH"] = os.pathsep.join((str(_TESTS), str(_TESTS.parent)))
    return env


def _run(command: list[str], project: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run a printed command, with this interpreter in place of ``uv run``."""
    argv = [sys.executable, "-m", *command[2:]]
    return subprocess.run(
        argv, cwd=project, env=env, capture_output=True, text=True, timeout=120, check=False
    )


def test_the_writers_command_fails_and_the_other_passes(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "conftest.py").write_text(_CONFTEST, encoding="utf-8")
    (project / "test_seeded.py").write_text(_SUSPECTS, encoding="utf-8")
    env = _seeded_env(tmp_path)
    writes.record_outside("created", str(tmp_path / "state" / "leak.json"), None, suspects=_PAIR)
    reader, writer = _alone_commands(writes.render())
    assert _run(reader, project, env).returncode == 0
    done = _run(writer, project, env)
    assert done.returncode == 1
    assert "touched dev-org's real folders" in done.stdout


def test_a_clean_session_prints_no_rerun_command() -> None:
    report = writes.render()
    assert writes.ALONE_HEADING not in report
    assert writes.ALONE_COMMAND not in report
    assert report.splitlines()[2:] == [
        "snapshot only: 0 changes",
        writes.split_line(0, 0),
        "No file was created or changed in them while the session ran.",
        f"{writes.UNPINNED_LINE}0",
        f"{writes.TOTAL_LINE}0",
    ]


def test_a_known_writer_prints_no_rerun_command() -> None:
    writes.record_outside("created", "/home/op/x.json", None, suspects=_PAIR)
    writes.name_known_writer("/home/op/x.json", _PAIR[1])
    assert writes.ALONE_HEADING not in writes.render()
