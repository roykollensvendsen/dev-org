"""The test run completes on a machine that has neither `gh` nor `tmux`.

A rented room, a fresh container or a contributor's laptop may have no
GitHub command-line tool and no tmux. The tests that need one of them must
then be reported as skipped, each with a reason that names the missing tool;
they must not stop the collection or fail (issue #355).

The proof runs the affected tests in a child pytest whose PATH holds nothing
but the `dev-org` command, which is what such a machine looks like to them.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).parent.parent


def _run_without_tools(tmp_path: pathlib.Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run a child pytest that can find `dev-org` on its PATH and nothing else."""
    command = shutil.which("dev-org")
    if command is None:
        pytest.skip("the command is not installed")
    bare = tmp_path / "bin"
    bare.mkdir()
    (bare / "dev-org").symlink_to(command)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", *arguments],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, "PATH": str(bare)},
        check=False,
    )


def test_the_live_pilot_is_skipped_where_gh_is_not_installed(tmp_path: pathlib.Path):
    r = _run_without_tools(tmp_path, "tests/test_live_pilot.py")
    report = r.stdout + r.stderr
    assert r.returncode == 0, report
    assert "gh is not installed or not authenticated" in report


def test_documented_commands_that_need_a_missing_tool_are_skipped_by_name(tmp_path: pathlib.Path):
    r = _run_without_tools(tmp_path, "tests/test_documented_commands.py", "-k", "ready-check or tmux")
    report = r.stdout + r.stderr
    assert r.returncode == 0, report
    assert "gh is not installed" in report
    assert "tmux is not installed" in report
    # Only the commands that really need the tool are skipped: plain
    # `dev-org tmux` prints its view without starting tmux, so it still runs.
    assert "passed" in report
