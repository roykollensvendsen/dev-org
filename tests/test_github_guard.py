"""The suite guard refuses a test that runs the real ``gh`` program (t-GH-4759).

DEL-R38 names GitHub as one of the five live systems a test must never touch,
and a test that runs the real ``gh`` program reads or changes the live board
with the operator's own login and only passes on a logged-in machine
(GEN-R52). The guard (``_github_guard.refuse_real_gh``) is an audit hook in
the spirit of the tmux guard: it fires in-process on ``subprocess.Popen``, so
a test cannot reach the real ``gh`` whether it drives it directly or through a
command. These tests prove the hook refuses a ``gh`` found outside the test's
own temporary folders with a message that names the command, and leaves a fake
``gh`` the test put in a temporary folder on its ``PATH`` alone.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import _github_guard
import pytest

_FAKE_GH = '#!/bin/sh\necho fake-gh-ran "$@"\n'


def _fake_gh_in(bin_dir: Path) -> Path:
    """Write an executable ``gh`` stand-in into ``bin_dir`` and return it."""
    bin_dir.mkdir(parents=True)
    program = bin_dir / "gh"
    program.write_text(_FAKE_GH, encoding="utf-8")
    program.chmod(0o755)
    return program


def test_a_fake_gh_in_a_temporary_folder_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A fake ``gh`` the test put in its own temporary folder is left alone.

    The test's own temporary folder is the suite's temp dir, so a ``gh`` that
    resolves there is the test's stand-in and runs as the test expects.
    """
    _fake_gh_in(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=os.pathsep)

    done = subprocess.run(["gh", "issue", "list"], capture_output=True, text=True, check=False)

    assert done.returncode == 0
    assert done.stdout.strip() == "fake-gh-ran issue list"


def test_a_gh_outside_the_temporary_folder_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A ``gh`` found outside the test's own temporary folders fails at once.

    The guard's notion of the suite's temporary folder is narrowed to one
    subfolder, and the fake ``gh`` lives a level above it on the ``PATH``, so
    it is exactly a real ``gh`` from the guard's point of view. The refusal
    names the command and says to fake it on the test's ``PATH``.
    """
    monkeypatch.setattr(_github_guard, "TEST_TMP", str(tmp_path / "sandbox"))
    _fake_gh_in(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=os.pathsep)

    with pytest.raises(PermissionError) as refusal:
        subprocess.run(["gh", "issue", "list"], capture_output=True, text=True, check=False)

    assert "gh" in str(refusal.value)
    assert "PATH" in str(refusal.value)


def test_a_non_gh_program_is_left_alone() -> None:
    """The guard polices only the ``gh`` program, never other commands."""
    assert not _github_guard.is_gh_program("git")
    assert not _github_guard.is_gh_program("/usr/bin/git")
    assert not _github_guard.is_gh_program("/usr/bin/ghostscript")


def test_a_gh_program_by_name_and_by_path_is_recognised() -> None:
    """The guard recognises ``gh`` by bare name and by full path."""
    assert _github_guard.is_gh_program("gh")
    assert _github_guard.is_gh_program("/usr/bin/gh")
    assert _github_guard.is_gh_program("/opt/homebrew/bin/gh")


def test_a_non_gh_program_runs_without_a_refusal() -> None:
    """An ordinary command a test runs is never mistaken for ``gh``."""
    done = subprocess.run(["git", "--version"], capture_output=True, text=True, check=False)
    assert done.returncode == 0


def test_a_real_gh_location_is_never_in_the_temporary_folder() -> None:
    """A system ``gh`` path does not lie inside the suite's temporary folder.

    A real ``gh`` installation lives in a system or user ``bin`` directory,
    never under the temporary folder, so ``is_in_test_tmp`` answers false and
    the hook refuses it. The path is named directly so the test needs no real
    ``gh`` installed.
    """
    assert not _github_guard.is_in_test_tmp(str(Path("/usr/bin/gh")))
    assert not _github_guard.is_in_test_tmp(str(Path("/home/op/.local/bin/gh")))
