"""The suite journals each git and sh a test runs, so a folder change names its command (issue #5020)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING

import conftest
from guards import child_commands

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _run_git(journal: Path, *args: str) -> int:
    env = {**os.environ, child_commands.JOURNAL_ENV: str(journal)}
    return subprocess.run(["git", *args], env=env, capture_output=True, check=False).returncode


def test_a_git_child_is_journalled_with_its_test(tmp_path: Path, request: pytest.FixtureRequest) -> None:
    journal = tmp_path / "journal.tsv"
    code = _run_git(journal, "no-such-command-5020")
    real = shutil.which("git", path=os.environ["PATH"].split(os.pathsep, 1)[1])
    assert real is not None
    assert code == subprocess.run([real, "no-such-command-5020"], capture_output=True, check=False).returncode
    lines = journal.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    test, start, end, command = lines[0].split("\t")
    assert test == request.node.nodeid
    assert command == "git no-such-command-5020"
    assert 0 < int(start) <= int(end)


def test_a_snapshot_change_names_the_commands_in_its_window(tmp_path: Path) -> None:
    journal = tmp_path / "journal.tsv"
    _run_git(journal, "--version")
    assert child_commands.since_clean(clean=True, journal=journal) == ()
    _run_git(journal, "--help")
    named = child_commands.since_clean(clean=False, journal=journal)
    assert len(named) == 1
    assert ": git --help (" in named[0]


def test_the_command_journal_stays_in_the_session_folder() -> None:
    session = os.path.realpath(tempfile.gettempdir())
    for place in (child_commands.JOURNAL, child_commands.WRAP_DIR):
        assert os.path.realpath(place).startswith(session + os.sep)
        assert not conftest.in_operator_folder(place)
    assert os.environ["PATH"].split(os.pathsep)[0] == str(child_commands.WRAP_DIR)
    assert os.environ[child_commands.JOURNAL_ENV] == str(child_commands.JOURNAL)
