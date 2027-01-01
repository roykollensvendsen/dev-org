"""A test's tmux call must name its own socket with ``-S`` (issue #5952, TMUX-R27).

The suite's throwaway ``TMUX_TMPDIR`` is shared by every test of a worker, so
a call that leaves out ``-S`` could reach another test's server. The guard
refuses such a call, and fails the test that made it even when the code under
test swallows the error.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import _tmux_guard
import pytest

if TYPE_CHECKING:
    from pathlib import Path

_SWALLOWS = """
import subprocess

def test_swallows_the_refusal():
    try:
        subprocess.run(["tmux", "list-sessions"], check=False)
    except RuntimeError:
        pass
"""


def test_a_call_without_a_socket_fails_the_test_and_names_it(pytester: pytest.Pytester) -> None:
    """AC1: the failure names the test and the command, even when the error was swallowed."""
    pytester.makepyfile(test_swallowing_tmux_caller=_SWALLOWS)
    # The hang guard's backstop needs a real stderr, which the in-process run captures.
    result = pytester.runpytest_inprocess(
        "-p", "_tmux_guard", "-p", "no:cacheprovider", "-o", "test_time_limit=0"
    )
    result.assert_outcomes(passed=1, errors=1)
    named = "*test_swallowing_tmux_caller.py::test_swallows_the_refusal ran `tmux list-sessions`*"
    result.stdout.fnmatch_lines([named])


def test_a_call_without_a_socket_is_refused() -> None:
    """AC2: a plain ``tmux`` call is refused before any process starts."""
    with _tmux_guard.refused():
        subprocess.run(["tmux", "list-sessions"], check=False)


def test_a_call_on_a_folder_name_alone_is_refused() -> None:
    """AC2: ``-L`` picks a socket inside the shared folder, so it is not the test's own."""
    assert _tmux_guard.unsafe_call(["tmux", "-L", "devorg-tmux", "list-sessions"]) is not None


def test_a_socket_among_the_operators_is_refused() -> None:
    """AC2: ``-S`` at the operator's own server is no socket of the test's."""
    operators = _tmux_guard.operators_folder() / "default"
    assert _tmux_guard.unsafe_call(["tmux", "-S", str(operators), "kill-server"]) is not None
    assert _tmux_guard.unsafe_call(["tmux", "-S", "relative/socket", "list-sessions"]) is not None


def test_a_call_on_a_socket_in_the_tests_own_folder_goes_through(tmp_path: Path) -> None:
    """AC2: ``-S`` with a socket under the test's ``tmp_path`` reaches tmux."""
    command = ["tmux", "-S", str(tmp_path / "s"), "list-sessions"]
    assert _tmux_guard.unsafe_call(command) is None
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    subprocess.run(command, check=False, capture_output=True)
    assert _tmux_guard.REFUSED == []


def test_asking_for_the_version_goes_through() -> None:
    """``tmux -V`` talks to no server, so it needs no socket."""
    assert _tmux_guard.unsafe_call(["/usr/bin/tmux", "-V"]) is None
