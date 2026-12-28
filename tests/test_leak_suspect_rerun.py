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
from _nested_run import plain_env

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_TESTS = pathlib.Path(__file__).parent

#: Two suspects that both start a shell: one writes the watched state folder, the other only lists it.
_SUSPECTS = """
import subprocess


def test_writer():
    subprocess.run(["sh", "-c", 'echo x > "$DEVORG_STATE_DIR/written.json"'], check=True)


def test_reader():
    subprocess.run(["sh", "-c", 'ls "$DEVORG_STATE_DIR"'], check=True)
"""

#: Stands in for ``uv run --all-extras pytest``: the same words, run by this suite's own Python.
_UV = f'#!/bin/sh\nshift 2\nexec {shlex.quote(sys.executable)} -m "$@"\n'

_READER = "test_fake.py::test_reader"
_WRITER = "test_fake.py::test_writer"
_PATH = "/home/op/x.json"


@pytest.fixture(autouse=True)
def _fresh_records() -> Iterator[None]:
    """Each test drives the report from empty records and leaves none behind."""
    writes.begin_session()
    yield
    writes.begin_session()


def _alone() -> list[str]:
    """Each rerun command the report prints, exactly as a reader would copy it."""
    lines = writes.render().splitlines()
    return [line.removeprefix(writes.ALONE_MARK) for line in lines if line.startswith(writes.ALONE_MARK)]


def test_each_suspect_gets_its_own_command_under_its_change() -> None:
    writes.record_outside("created", _PATH, _READER, suspects=(_WRITER,))
    writes.record_outside("created", "/home/op/y.json", _READER)
    lines = writes.render().splitlines()
    first = next(i for i, line in enumerate(lines) if _PATH in line)
    second = next(i for i, line in enumerate(lines) if "/home/op/y.json" in line)
    expected = [f"{writes.ALONE_MARK}{writes.ALONE_COMMAND} {name}" for name in (_READER, _WRITER)]
    assert [line for line in lines[first:second] if line.startswith(writes.ALONE_MARK)] == expected
    assert lines[second + 1] == expected[0]


def test_a_test_that_only_started_a_child_gets_a_command_too() -> None:
    writes.record_outside("created", _PATH, _READER)
    writes.name_starters([_PATH], (f"{_WRITER} (sh)",))
    assert [shlex.split(line)[-1] for line in _alone()] == [_READER, _WRITER]


def test_a_test_id_with_a_comma_and_spaces_stays_one_argument() -> None:
    name = "test_fake.py::test_case[a, b]"
    writes.record_outside("created", _PATH, name)
    assert [shlex.split(line)[-1] for line in _alone()] == [name]


def _project(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A small suite that loads the folder snapshot as the real one does, and its environment."""
    project = tmp_path / "project"
    tools = tmp_path / "bin"
    scratch = tmp_path / "scratch"
    for folder in (project, tools, scratch):
        folder.mkdir()
    (project / "test_fake.py").write_text(_SUSPECTS, encoding="utf-8")
    (project / "conftest.py").write_text('pytest_plugins = ["_live_folders_guard"]\n', encoding="utf-8")
    (tools / "uv").write_text(_UV, encoding="utf-8")
    (tools / "uv").chmod(0o755)
    env = plain_env()
    env["PATH"] = os.pathsep.join([str(tools), env["PATH"]])
    env["PYTHONPATH"] = os.pathsep.join([str(_TESTS), str(_TESTS.parent / "src")])
    env["TMPDIR"] = str(scratch)
    return project, env


def test_the_writers_command_fails_on_the_change_and_the_other_passes(tmp_path: Path) -> None:
    project, env = _project(tmp_path)
    writes.record_outside("created", _PATH, None, suspects=(_READER, _WRITER))
    reader, writer = (
        subprocess.run(
            ["sh", "-c", line], cwd=project, env=env, capture_output=True, text=True, check=False, timeout=120
        )
        for line in _alone()
    )
    assert writer.returncode == 1, writer.stdout + writer.stderr
    assert f"{_WRITER} touched dev-org's real folders" in writer.stdout
    assert "written.json" in writer.stdout
    assert reader.returncode == 0, reader.stdout + reader.stderr
    assert "1 passed" in reader.stdout


def test_a_session_without_such_a_change_prints_no_rerun_command() -> None:
    clean = writes.render()
    assert clean.splitlines()[2:] == [
        "snapshot only: 0 changes",
        writes.split_line(0, 0),
        "No file was created or changed in them while the session ran.",
        f"{writes.UNPINNED_LINE}0",
        f"{writes.TOTAL_LINE}0",
    ]
    writes.record("open", _PATH)
    assert _alone() == []


def test_a_change_with_a_known_writer_has_no_suspect_to_rerun() -> None:
    writes.record_outside("created", _PATH, _READER, suspects=(_WRITER,))
    writes.name_known_writer(_PATH, _WRITER)
    assert _alone() == []
