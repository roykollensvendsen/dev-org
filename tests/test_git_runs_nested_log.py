"""A pytest started inside a test keeps its own ``git`` log (issue #5457).

A nested run inherits the parent's environment, the ``git`` wrapper on its
``PATH`` included. It used to read the parent's log from the first byte, so a
``git`` run the parent made in ``/tmp`` before it started was named as the
writer of every file the nested run's tests saw change under ``/tmp``.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import git_runs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_EARLIER = "tests/test_earlier.py::test_ran_git_in_tmp\t/tmp\t/home/someone\tlog\n"


def _inherit(monkeypatch: pytest.MonkeyPatch, parent_log: Path) -> None:
    """The environment a nested run gets: the wrapper on ``PATH`` and the parent's log with one run in it."""
    parent_log.write_text(_EARLIER, encoding="utf-8")
    monkeypatch.setattr(git_runs, "_OFFSET", {})
    monkeypatch.setenv("PATH", os.pathsep.join((str(git_runs.SHIM_DIR), os.environ.get("PATH", ""))))
    monkeypatch.setenv("DEVORG_GIT_SHIM_LOG", str(parent_log))
    monkeypatch.delenv("DEVORG_SHELL_SHIM_LOG", raising=False)


def test_a_nested_run_names_no_writer_from_runs_its_parent_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inherit(monkeypatch, tmp_path / "parent.log")
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    git_runs.install(tmp_path / "own.log")
    assert os.environ["DEVORG_GIT_SHIM_LOG"] == str(tmp_path / "own.log")
    assert git_runs.writer("/tmp/somewhere/leaked", git_runs.take()) == ""  # noqa: S108 - a path, never opened


def test_a_parallel_worker_shares_the_log_but_skips_what_came_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _inherit(monkeypatch, tmp_path / "parent.log")
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    git_runs.install(tmp_path / "own.log")
    assert os.environ["DEVORG_GIT_SHIM_LOG"] == str(tmp_path / "parent.log")
    assert git_runs.take() == []
