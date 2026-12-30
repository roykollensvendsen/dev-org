"""The suite cannot reach the operator's tmux server (issue #4769)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import _tmux_guard
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What ``TMUX`` holds inside the operator's tmux: the live socket, a pid, a session.
_LIVE = "live-socket,1,0"


def test_the_suite_points_tmux_at_a_throwaway_folder() -> None:
    folder = Path(os.environ["TMUX_TMPDIR"]).resolve()
    assert folder.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert folder.name.startswith("devorg-test-tmux-")
    assert "TMUX" not in os.environ
    assert "TMUX_PANE" not in os.environ


@pytest.mark.parametrize("name", ["TMUX", "TMUX_PANE"])
def test_a_tmux_call_with_a_session_variable_set_fails_and_names_it(tmp_path: Path, name: str) -> None:
    env = {**os.environ, name: _LIVE}
    test = os.environ["PYTEST_CURRENT_TEST"].split(" (")[0]
    with _tmux_guard.refused(match=f"with {name} still set") as found:
        subprocess.run(["tmux", "-S", str(tmp_path / "s"), "list-sessions"], env=env, check=False)
    assert test in str(found.value)


def test_a_tmux_call_inheriting_tmux_from_the_test_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMUX", _LIVE)
    with _tmux_guard.refused(match="with TMUX still set"):
        subprocess.run(["tmux", "-S", str(tmp_path / "s"), "list-sessions"], check=False)


@pytest.fixture
def short_socket() -> Iterator[str]:
    """A socket path short enough for tmux, in a folder of the system's temporary one."""
    folder = tempfile.mkdtemp(prefix="dt-", dir=Path(os.sep, "tmp"))
    yield str(Path(folder) / "s")
    shutil.rmtree(folder, ignore_errors=True)


def test_a_cleared_tmux_call_on_its_own_socket_reaches_its_own_server(short_socket: str) -> None:
    env = {k: v for k, v in os.environ.items() if k not in _tmux_guard.SESSION_VARIABLES}
    socket = short_socket
    try:
        subprocess.run(["tmux", "-S", socket, "new-session", "-d", "-s", "own"], env=env, check=True)
    except FileNotFoundError:
        pytest.skip("tmux is not installed")
    try:
        listed = subprocess.run(
            ["tmux", "-S", socket, "list-sessions", "-F", "#S"],
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        assert listed.stdout.split() == ["own"]
    finally:
        subprocess.run(["tmux", "-S", socket, "kill-server"], env=env, check=False)


def test_a_tmux_call_without_its_own_socket_fails() -> None:
    env = {k: v for k, v in os.environ.items() if k != "TMUX_TMPDIR"}
    with _tmux_guard.refused():
        subprocess.run(["tmux", "list-sessions"], env=env, check=False)


def test_a_tmux_call_on_its_own_socket_is_let_through(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "TMUX_TMPDIR"}
    try:
        subprocess.run(
            ["tmux", "-S", str(tmp_path / "s"), "list-sessions"],
            env=env,
            check=False,
            capture_output=True,
        )
    except FileNotFoundError:
        pytest.skip("tmux is not installed")
