"""The test run completes on a machine that has neither `gh` nor `tmux`.

A rented room, a fresh container or a contributor's laptop may have no
GitHub command-line tool and no tmux. The tests that need one of them must
then be reported as skipped, each with a reason that names the missing tool;
they must not stop the collection or fail (issue #355).

The proof runs the affected tests in a child pytest whose PATH holds nothing
but the `dev-org` command and a shell, which is what such a machine looks like to them.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest
from _nested_run import child_pytest, isolated_env, this_checkouts_command

if TYPE_CHECKING:
    import pathlib
    import subprocess


def _run_without_tools(tmp_path: pathlib.Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run a child pytest that can find `dev-org` and `sh` on its PATH and nothing else.

    Every machine has a shell, and the tests start it by name so the run
    wrapper logs it (issue #5203); only `gh` and `tmux` are missing here.
    The child keeps a state folder of its own, so a delivery loop writing the
    operator's log at the same time cannot fail it (issue #1176).
    """
    command = this_checkouts_command()
    shell = shutil.which("sh")
    if command is None or shell is None:
        pytest.skip("the command or a shell is not installed")
    bare = tmp_path / "bin"
    bare.mkdir()
    (bare / "dev-org").symlink_to(command)
    (bare / "sh").symlink_to(shell)
    env = isolated_env(tmp_path)
    env["PATH"] = str(bare)
    return child_pytest(env, tmp_path, *arguments)


def test_the_live_pilot_is_skipped_where_gh_is_not_installed(tmp_path: pathlib.Path) -> None:
    r = _run_without_tools(tmp_path, "src/dev_org/foundation/state/tests/test_live_pilot.py")
    report = r.stdout + r.stderr
    assert r.returncode == 0, report
    assert "gh is not installed or not authenticated" in report


def test_documented_commands_that_need_a_missing_tool_are_skipped_by_name(tmp_path: pathlib.Path) -> None:
    r = _run_without_tools(tmp_path, "tests/test_documented_commands.py", "-k", "ready-check or tmux")
    report = r.stdout + r.stderr
    assert r.returncode == 0, report
    assert "gh is not installed" in report
    assert "tmux is not installed" in report
    # Only the commands that really need the tool are skipped: plain
    # `dev-org tmux` prints its view without starting tmux, so it still runs.
    assert "passed" in report
