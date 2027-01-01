"""A command run with two folders read-only cannot write there (issue #5084).

Every test mounts folders it made itself under ``tmp_path``, never the
operator's real settings or state folder.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.machines.runtime.readonly_mount import NOT_AVAILABLE, run_readonly

if TYPE_CHECKING:
    from pathlib import Path

needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap is not installed")


def _two_folders(tmp_path: Path) -> tuple[Path, Path]:
    """A stand-in settings folder and state folder, both made by the test."""
    config = tmp_path / "config" / "dev-org"
    state = tmp_path / "state" / "dev-org"
    config.mkdir(parents=True)
    state.mkdir(parents=True)
    return config, state


@needs_bwrap
@pytest.mark.parametrize("which", [0, 1])
def test_a_write_in_either_folder_fails_and_names_command_and_folder(tmp_path: Path, which: int) -> None:
    folders = _two_folders(tmp_path)
    target = folders[which] / "leak.txt"
    command = ["sh", "-c", f"echo leak > {target}"]

    result = run_readonly(command, folders)

    assert result.available
    assert result.returncode != 0
    assert not target.exists()
    assert "sh -c" in result.message
    assert str(folders[which]) in result.message


def test_without_bwrap_nothing_runs_and_the_result_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = _two_folders(tmp_path)
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    marker = tmp_path / "ran.txt"

    result = run_readonly(["/bin/sh", "-c", f"echo ran > {marker}"], folders)

    assert not result.available
    assert result.returncode is None
    assert result.message == NOT_AVAILABLE
    assert not marker.exists()


@needs_bwrap
def test_a_write_outside_the_folders_runs_as_without_the_helper(tmp_path: Path) -> None:
    folders = _two_folders(tmp_path)
    outside = tmp_path / "work" / "out.txt"
    outside.parent.mkdir()

    result = run_readonly(["sh", "-c", f"echo fine > {outside}"], folders)

    assert result.ok
    assert outside.read_text() == "fine\n"
    assert all(folder.is_relative_to(tmp_path) for folder in folders)
