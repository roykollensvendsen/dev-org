"""The suite cannot reach the operator's tmux server (issue #4769)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import pytest


def test_the_suite_points_tmux_at_a_throwaway_folder() -> None:
    folder = Path(os.environ["TMUX_TMPDIR"]).resolve()
    assert folder.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert folder.name.startswith("devorg-test-tmux-")
    assert "TMUX" not in os.environ


def test_a_tmux_call_without_its_own_socket_fails() -> None:
    env = {k: v for k, v in os.environ.items() if k != "TMUX_TMPDIR"}
    with pytest.raises(RuntimeError, match="tmux list-sessions"):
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
