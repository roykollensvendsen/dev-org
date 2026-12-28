"""A pytest run started inside a test keeps its ``git`` log apart from its parent's (issue #5457).

The nested run finds the ``git`` wrapper already on ``PATH``, handed down by
the parent run. It must still log to a log of its own, and a run the parent
logged before the nested run installed the wrapper must never be named as the
writer of a file the nested run finds changed.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import git_runs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_PARENT_TEST = "tests/test_parent.py::ran_git_in_a_wide_folder"


def _parent_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Set up the environment a parent run hands down, with one ``git`` and one shell run logged."""
    line = f"{_PARENT_TEST}\t{tmp_path}\t\tstatus\n"
    for name in ("parent-git.log", "parent-shell.log"):
        (tmp_path / name).write_text(line)
    monkeypatch.setattr(git_runs, "_OFFSET", {})
    monkeypatch.setenv("PATH", os.pathsep.join((str(git_runs.SHIM_DIR), os.environ.get("PATH", ""))))
    monkeypatch.setenv("DEVORG_REAL_GIT", "/usr/bin/git")
    monkeypatch.setenv("DEVORG_GIT_SHIM_LOG", str(tmp_path / "parent-git.log"))
    monkeypatch.setenv("DEVORG_SHELL_SHIM_LOG", str(tmp_path / "parent-shell.log"))
    return tmp_path / "nested-git.log"


def test_a_nested_run_logs_git_to_a_log_of_its_own(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    own = _parent_run(monkeypatch, tmp_path)
    handed_down = os.environ["PATH"]

    git_runs.install(own)

    assert os.environ["DEVORG_GIT_SHIM_LOG"] == str(own)
    assert os.environ["DEVORG_REAL_GIT"] == "/usr/bin/git"
    assert os.environ["PATH"] == handed_down


def test_a_run_logged_before_install_names_no_writer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_runs.install(_parent_run(monkeypatch, tmp_path))

    runs = git_runs.take()

    assert runs == []
    assert git_runs.writer(str(tmp_path / "written-by-the-nested-run"), runs) == ""


def test_a_git_run_before_the_first_nested_test_is_not_put_down_to_the_parent_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PYTEST_CURRENT_TEST", f"{_PARENT_TEST} (call)")
    own = _parent_run(monkeypatch, tmp_path)
    git_runs.install(own)

    command = [str(git_runs.SHIM_DIR / "git"), "--version"]
    subprocess.run(command, cwd=tmp_path, capture_output=True, check=True)

    assert [run.test for run in git_runs.read(own)] == [""]


def test_a_run_logged_after_install_is_still_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_runs.install(_parent_run(monkeypatch, tmp_path))
    with (tmp_path / "parent-shell.log").open("a") as log:
        log.write(f"tests/test_nested.py::later\t{tmp_path}\t\tsh -c true\n")

    runs = git_runs.take()

    assert [run.test for run in runs] == ["tests/test_nested.py::later"]
