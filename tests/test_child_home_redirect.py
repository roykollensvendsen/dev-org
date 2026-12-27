"""A test's git and shell children get a throwaway home (issue #4916, DEL-R38).

A child that is not Python carries no write guard, so the suite points the
home folders every child inherits at the test's own temporary folder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from conftest import OPERATOR_HOME

_FOLDERS = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")


def _child_sees(name: str, env: dict[str, str] | None = None) -> str:
    """The value a shell child reads for one environment setting."""
    done = subprocess.run(
        ["sh", "-c", f'printf %s "${name}"'], capture_output=True, text=True, check=True, env=env
    )
    return done.stdout


def _inside(path: str, folder: Path) -> bool:
    resolved = os.path.realpath(path)
    return resolved.startswith(os.path.realpath(folder) + os.sep)


def test_every_child_sees_home_folders_inside_the_test_folder(
    the_operators_loop_is_left_alone: Path,
) -> None:
    root = the_operators_loop_is_left_alone
    for name in _FOLDERS:
        seen = _child_sees(name)
        assert _inside(seen, root), f"{name}={seen}"


@pytest.mark.real_home
def test_a_shell_write_under_home_state_lands_in_the_test_folder(
    the_operators_loop_is_left_alone: Path,
) -> None:
    operator_state = Path(OPERATOR_HOME) / ".local" / "state" / "dev-org"
    marker = "devorg-4916-child-write"
    script = f'mkdir -p "$HOME/.local/state/dev-org" && echo x > "$HOME/.local/state/dev-org/{marker}"'
    subprocess.run(["sh", "-c", script], check=True)
    written = the_operators_loop_is_left_alone / "home" / ".local" / "state" / "dev-org" / marker
    assert written.read_text(encoding="utf-8") == "x\n"
    assert not os.path.lexists(operator_state / marker)


def test_a_home_the_test_sets_for_a_child_is_kept(tmp_path: Path) -> None:
    own = str(tmp_path / "own-home")
    assert _child_sees("HOME", env={**os.environ, "HOME": own}) == own


def test_a_child_still_finds_the_machines_rust_toolchain(
    the_operators_loop_is_left_alone: Path,
) -> None:
    """``cargo`` looks in ``$HOME/.cargo`` unless told; the throwaway home has none."""
    root = the_operators_loop_is_left_alone
    for name in ("CARGO_HOME", "RUSTUP_HOME"):
        seen = _child_sees(name)
        assert seen, f"{name} is unset, so a child looks under the throwaway home"
        assert not _inside(seen, root), f"{name}={seen}"
