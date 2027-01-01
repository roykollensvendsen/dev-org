"""The front door commands use to ask about the machine's room (issue #3412)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.adapters.machines.runtime import capacity, disk_guard
from dev_org.entries.commands.modules import Use, graph_lines, read_modules, within
from dev_org.foundation.state import forms
from dev_org.model.machines.places import parse_limits
from dev_org.service.loop.loop_control import machine_room

COMMANDS = Path(__file__).resolve().parents[1] / "src" / "dev_org" / "entries" / "commands"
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
    monkeypatch.setattr(disk_guard, "low_disk", lambda folders, **_floor: seen.append(folders))
    assert machine_room.low_disk_check()() is None
    assert seen
    assert seen[0][0] == tmp_path


def _imports(path: Path) -> list[str]:
    """Every dotted name a file imports, both the module and each name taken from it."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
            names += [f"{node.module}.{alias.name}" for alias in node.names]
    return names


def _runtime_imports(path: Path) -> list[str]:
    return [name for name in _imports(path) if within(name, "dev_org.adapters.machines.runtime")]


@pytest.mark.parametrize("command", ["flow/__init__.py", "work/__init__.py"])
def test_the_command_asks_the_front_door(command: str) -> None:
    """Both commands that need the machine's room take it from the front door."""
    assert "dev_org.service.loop.loop_control.machine_room" in _imports(COMMANDS / command)


def test_the_module_list_shows_the_front_door_s_use_of_the_runtime() -> None:
    """Loop control declares the runtime, and the printed module list shows it.

    The drawn page is not compared: main redraws it, never a delivery (issue #4315).
    """
    modules = read_modules(COMMANDS.parents[1])
    loop_control = next(module for module in modules if module.name == "dev_org.service.loop.loop_control")
    assert loop_control.uses is not None
    assert Use("dev_org.adapters.machines.runtime") in loop_control.uses
    lines = graph_lines(modules)
    own_lines = lines[lines.index("dev_org.service.loop.loop_control") + 1 :]
    assert "  -> dev_org.adapters.machines.runtime [module]" in own_lines[: len(loop_control.uses)]


def test_no_command_imports_the_runtime() -> None:
    """Commands reach the machine only through the front door, never the runtime itself."""
    files = sorted(COMMANDS.rglob("*.py"))
    offenders = {
        str(path.relative_to(COMMANDS)): found for path in files if (found := _runtime_imports(path))
    }
    assert offenders == {}
