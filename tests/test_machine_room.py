"""The front door commands use to ask about the machine's room (issue #3412)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.places import parse_limits
from dev_org.loop_control import machine_room
from dev_org.runtime import capacity, disk_guard
from dev_org.state import forms

if TYPE_CHECKING:
    import pytest

COMMANDS = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "commands"
FIXED = capacity.Machine(cores=8, free_memory=6 * 1024**3, free_disk={})


def _fixed_machine(folders: list[Path]) -> capacity.Machine:
    return capacity.Machine(FIXED.cores, FIXED.free_memory, {str(f): 30 * 1024**3 for f in folders})


def test_places_match_the_runtime_for_the_same_limits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The front door counts the same places as the runtime for the work folder."""
    monkeypatch.setattr(forms, "work_dir", lambda: tmp_path)
    monkeypatch.setattr(capacity, "read_machine", _fixed_machine)
    limits = parse_limits("")
    running = machine_room.InFlight()
    ours = machine_room.places(limits, running.count)()
    theirs = capacity.machine_places(tmp_path, limits, running.count)()
    assert ours == theirs
    assert machine_room.places(limits, lambda: 2)() == capacity.machine_places(tmp_path, limits, lambda: 2)()


def test_low_disk_check_measures_the_work_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The low-disk check looks under the work folder the front door fills in."""
    seen: list[list[Path]] = []
    monkeypatch.setattr(forms, "work_dir", lambda: tmp_path)
    monkeypatch.setattr(disk_guard, "low_disk", seen.append)
    assert machine_room.low_disk_check()() is None
    assert seen
    assert seen[0][0] == tmp_path


def _runtime_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    names += [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    names += [
        f"dev_org.{alias.name}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "dev_org"
        for alias in node.names
    ]
    return [name for name in names if name == "dev_org.runtime" or name.startswith("dev_org.runtime.")]


def test_no_command_imports_the_runtime() -> None:
    """Commands reach the machine only through the front door, never the runtime itself."""
    files = sorted(COMMANDS.rglob("*.py"))
    offenders = {
        str(path.relative_to(COMMANDS)): found for path in files if (found := _runtime_imports(path))
    }
    assert offenders == {}
