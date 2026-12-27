"""A shell child's write is named under the test that started it (DEL-R38, issue #4963).

A child that is not Python writes past every audit hook; only the folder
snapshot of ``_live_folders_guard`` sees it. These runs of their own point the
real home at a throwaway one, so the state folder they watch is a stand-in.
"""

from __future__ import annotations

import textwrap
from typing import TYPE_CHECKING

from test_live_folders_guard import _failed, _run_inner, _throwaway_home

if TYPE_CHECKING:
    from pathlib import Path

#: One test whose shell child writes the stand-in state folder.
SHELL_WRITES_STATE = textwrap.dedent(
    """
    import subprocess
    from pathlib import Path

    def test_shell_writes_state():
        target = Path.home() / ".local" / "state" / "dev-org" / "leak.json"
        subprocess.run(["sh", "-c", f"echo x > '{target}'"], check=True)
    """
)

#: One test whose shell child writes only its own temporary folder.
SHELL_WRITES_OWN = textwrap.dedent(
    """
    import subprocess

    def test_shell_writes_own(tmp_path):
        subprocess.run(["sh", "-c", f"echo x > '{tmp_path / 'own.json'}'"], check=True)
    """
)

_TEST = "test_children.py::test_shell_writes_state"


def test_a_shell_child_writing_the_state_folder_fails_naming_test_and_path(tmp_path: Path) -> None:
    home = _throwaway_home(tmp_path)
    result = _run_inner(home, tmp_path / "run", SHELL_WRITES_STATE)
    leak = home / ".local" / "state" / "dev-org" / "leak.json"
    assert result.returncode == 1, result.stdout
    assert _failed(_TEST, result.stdout), result.stdout
    assert f"{_TEST} touched dev-org's real folders (DEL-R38, BOX-R7): created {leak};" in result.stdout


def test_a_shell_child_write_is_listed_under_its_test_as_caught_by_the_snapshot(tmp_path: Path) -> None:
    home = _throwaway_home(tmp_path)
    result = _run_inner(home, tmp_path / "run", SHELL_WRITES_STATE)
    leak = home / ".local" / "state" / "dev-org" / "leak.json"
    listed = result.stdout.split("These files were created or changed while the session ran:", 1)[-1]
    entry = f"  - created  {leak}  (while "
    marked = f"{_TEST} ran)  [caught by the folder snapshot"
    assert [line for line in listed.splitlines() if line.startswith(entry) and marked in line], result.stdout
    assert "snapshot only: 1 changes" in result.stdout


def test_a_shell_child_writing_only_its_own_folder_passes_and_reports_none(tmp_path: Path) -> None:
    home = _throwaway_home(tmp_path)
    result = _run_inner(home, tmp_path / "run", SHELL_WRITES_OWN)
    assert result.returncode == 0, result.stdout
    assert "No file was created or changed in them while the session ran." in result.stdout
    assert "snapshot only: 0 changes" in result.stdout
