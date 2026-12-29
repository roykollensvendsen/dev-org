"""A test's tmux call must name its own socket with ``-S`` (TMUX-R27, issue #5764).

The suite's throwaway ``TMUX_TMPDIR`` alone is not enough: a call that leaves
out ``-S`` leans on the environment to stay away from the operator's server.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import _tmux_guard
import pytest

_TESTS_DIR = Path(__file__).resolve().parent

_SUITE = """
import subprocess
import sys

import _tmux_guard

sys.addaudithook(_tmux_guard.refuse_live_tmux)


def test_swallows_a_call_without_a_socket():
    try:
        subprocess.run(["tmux", "list-sessions"], capture_output=True, check=False)
    except RuntimeError:
        pass


def test_names_its_own_socket(tmp_path):
    try:
        subprocess.run(
            ["tmux", "-S", str(tmp_path / "s"), "list-sessions"], capture_output=True, check=False
        )
    except FileNotFoundError:
        pass
"""


def test_a_call_without_a_socket_is_refused_under_the_suites_own_folder(
    request: pytest.FixtureRequest,
) -> None:
    assert os.environ["TMUX_TMPDIR"].rstrip("/").rsplit("/", 1)[-1].startswith("devorg-test-tmux-")
    with pytest.raises(RuntimeError) as refused:
        subprocess.run(["tmux", "list-sessions"], capture_output=True, check=False)
    assert request.node.nodeid in str(refused.value)
    assert "`tmux list-sessions`" in str(refused.value)
    assert _tmux_guard.take_refusals(request.node.nodeid) == ["tmux list-sessions"]


def test_a_call_on_the_tests_own_socket_is_let_through(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    try:
        subprocess.run(["tmux", "-S", str(tmp_path / "s"), "list-sessions"], capture_output=True, check=False)
    except FileNotFoundError:
        pytest.skip("tmux is not installed")
    assert _tmux_guard.take_refusals(request.node.nodeid) == []


def test_a_command_line_is_judged_by_its_socket_option() -> None:
    assert _tmux_guard.unsafe_call("tmux kill-session -t x") == "tmux kill-session -t x"
    assert (
        _tmux_guard.unsafe_call(["/usr/bin/tmux", "-L", "devorg-tmux", "ls"])
        == "/usr/bin/tmux -L devorg-tmux ls"
    )
    assert _tmux_guard.unsafe_call("tmux -S /tmp/x/s kill-server") is None
    assert _tmux_guard.unsafe_call(["tmux", "-S/tmp/x/s", "ls"]) is None
    assert _tmux_guard.unsafe_call(["/usr/bin/tmux", "-V"]) is None
    assert _tmux_guard.unsafe_call(["tmux", "-V", "kill-server"]) == "tmux -V kill-server"
    assert _tmux_guard.unsafe_call(["git", "status"]) is None


def test_a_stand_in_tmux_under_the_tests_folder_passes(tmp_path: Path) -> None:
    stand_in = tmp_path / "tmux"
    stand_in.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stand_in.chmod(0o755)
    assert _tmux_guard.unsafe_call(["tmux", "ls"], {"PATH": str(tmp_path)}) is None
    assert _tmux_guard.unsafe_call(["tmux", "ls"], {"PATH": "/usr/bin:/bin"}) == "tmux ls"


def test_only_a_call_without_its_own_socket_fails_its_test(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_TESTS_DIR))
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    pytester.makepyfile(test_tmux_calls=_SUITE)
    done = pytester.runpytest_subprocess(
        "-p", "_tmux_socket_guard", "-p", "no:randomly", "-p", "no:cacheprovider", timeout=60
    )
    done.assert_outcomes(passed=2, errors=1)
    done.stdout.fnmatch_lines(
        [
            "*ERROR at teardown of test_swallows_a_call_without_a_socket*",
            "*test_swallows_a_call_without_a_socket ran tmux without a socket of its own: tmux list-*",
        ]
    )
