"""A shell or git child of a test writes into the test's own home (issue #5028, DEL-R38).

The throwaway home is set up in ``tests/conftest.py`` (issue #4916); these
tests prove the cases the issue names: a shell touching the config folder,
and git finding an identity of its own with no hooks from the operator.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import OPERATOR_HOME

#: These proofs compare the operator's real folders (issue #5168).
pytestmark = pytest.mark.real_home

_OPERATOR_FOLDERS = (
    Path(OPERATOR_HOME) / ".config" / "dev-org",
    Path(OPERATOR_HOME) / ".local" / "state" / "dev-org",
)


def _listing(folder: Path) -> set[str]:
    """The names directly inside one folder, or nothing when it is missing."""
    return {entry.name for entry in folder.iterdir()} if folder.is_dir() else set()


def _git_config(root: Path, key: str) -> str:
    done = subprocess.run(
        ["git", "config", "--global", "--get", key], capture_output=True, text=True, check=False, cwd=root
    )
    return done.stdout.strip()


def test_a_shell_touch_under_home_config_leaves_the_operators_folders_unchanged(
    the_operators_loop_is_left_alone: Path,
) -> None:
    before = [_listing(folder) for folder in _OPERATOR_FOLDERS]
    script = 'mkdir -p "$HOME/.config/dev-org" && touch "$HOME/.config/dev-org/x"'
    subprocess.run(["sh", "-c", script], check=True)
    assert (the_operators_loop_is_left_alone / "home" / ".config" / "dev-org" / "x").exists()
    assert [_listing(folder) for folder in _OPERATOR_FOLDERS] == before


def test_git_in_a_test_has_its_own_identity_and_no_operator_hooks(
    the_operators_loop_is_left_alone: Path,
) -> None:
    root = the_operators_loop_is_left_alone
    assert _git_config(root, "user.name") == "dev-org test"
    assert _git_config(root, "user.email") == "test@dev-org.invalid"
    assert _git_config(root, "core.hooksPath") == ""
    repo = root / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "test: start"], check=True)
    live_hooks = [hook.name for hook in (repo / ".git" / "hooks").glob("*") if hook.suffix != ".sample"]
    assert live_hooks == []
