"""Programs a test starts get a throwaway home folder (issue #5108).

A child that is not Python carries no write guard, so it must inherit a home
inside the test's own temporary folder for its writes to land there.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from conftest import OPERATOR_FOLDERS

NAMES = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME")


def _snapshot() -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}
    for folder in OPERATOR_FOLDERS:
        place = Path(folder)
        seen[folder] = sorted(str(p) for p in place.rglob("*")) if place.is_dir() else []
    return seen


def test_a_child_sees_all_three_home_folders_inside_the_test_folder(
    the_operators_loop_is_left_alone: Path,
) -> None:
    root = os.path.realpath(the_operators_loop_is_left_alone)
    script = "; ".join(f'echo "${name}"' for name in NAMES)
    seen = subprocess.run(["sh", "-c", script], capture_output=True, text=True, check=True).stdout.split()
    assert len(seen) == len(NAMES)
    for value in seen:
        assert os.path.realpath(value).startswith(root + os.sep)


def test_git_global_and_a_shell_echo_land_in_the_test_home(
    the_operators_loop_is_left_alone: Path,
) -> None:
    before = _snapshot()
    subprocess.run(["git", "config", "--global", "devorg.probe", "5108"], check=True)
    subprocess.run(["sh", "-c", "mkdir -p ~/.config/dev-org && echo leak > ~/.config/dev-org/x"], check=True)
    home = the_operators_loop_is_left_alone / "home"
    assert "5108" in (home / ".gitconfig").read_text(encoding="utf-8")
    assert (home / ".config" / "dev-org" / "x").read_text(encoding="utf-8") == "leak\n"
    assert _snapshot() == before
