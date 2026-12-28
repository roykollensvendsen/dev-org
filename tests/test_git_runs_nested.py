"""A pytest started inside another reads only its own git run log (issue #5463).

The inner session inherits the outer worker's environment, with the git
wrapper already on ``PATH``. It used to keep the outer worker's log too, and
read it from its first byte, so a git run an unrelated earlier test made in
``/tmp`` was named as the writer of the inner test's leaked file.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import git_runs

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_an_inner_session_takes_no_run_from_the_outer_sessions_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outer = tmp_path / "outer.log"
    outer.write_text("tests/test_earlier.py::test_runs_git\t/tmp\t/home/x\tlog -1\n", encoding="utf-8")
    monkeypatch.setenv("DEVORG_GIT_SHIM_LOG", str(outer))
    monkeypatch.setenv("PATH", os.pathsep.join((str(git_runs.SHIM_DIR), os.environ.get("PATH", ""))))
    monkeypatch.delenv("DEVORG_SHELL_SHIM_LOG", raising=False)
    monkeypatch.setattr(git_runs, "_OFFSET", {})

    git_runs.install(tmp_path / "inner.log")

    assert os.environ["DEVORG_GIT_SHIM_LOG"] == str(tmp_path / "inner.log")
    assert git_runs.take() == []
