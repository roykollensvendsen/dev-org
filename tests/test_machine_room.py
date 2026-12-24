"""The front door commands use to ask about the machine's room (issue #3412)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org.commands.modules import Use, graph_lines, read_modules, within
from dev_org.core.places import parse_limits
from dev_org.loop_control import machine_room
from dev_org.runtime import capacity, disk_guard
from dev_org.state import forms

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


def test_the_counter_and_the_draining_room_are_the_runtime_s_own() -> None:
    """The front door hands these two on as they are, never a copy that could drift."""
    assert machine_room.InFlight is capacity.InFlight
    assert machine_room.with_draining is capacity.with_draining


def test_the_shortcut_note_marks_both_commands_runtime_rows_done() -> None:
    """The design note marks the two commands' machine imports done, naming issue #3584."""
    page = (COMMANDS.parents[2] / "docs" / "design" / "shortcut-imports.md").read_text(encoding="utf-8")
    commands = ("| `src/dev_org/commands/flow.py` |", "| `src/dev_org/commands/work.py` |")
    rows = [line for line in page.splitlines() if line.startswith(commands) and "| runtime." in line]
    assert len(rows) == 5
    assert [row for row in rows if "(done, " not in row or "#3584" not in row] == []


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
    return [name for name in _imports(path) if within(name, "dev_org.runtime")]


@pytest.mark.parametrize("command", ["flow.py", "work.py"])
def test_the_command_asks_the_front_door(command: str) -> None:
    """Both commands that need the machine's room take it from the front door."""
    assert "dev_org.loop_control.machine_room" in _imports(COMMANDS / command)


def test_the_module_list_shows_the_front_door_s_use_of_the_runtime() -> None:
    """Loop control declares the runtime, and the design note prints the declared list."""
    modules = read_modules(COMMANDS.parent)
    loop_control = next(module for module in modules if module.name == "dev_org.loop_control")
    assert loop_control.uses is not None
    assert Use("dev_org.runtime") in loop_control.uses
    page = (COMMANDS.parents[2] / "docs" / "design" / "module-map.md").read_text(encoding="utf-8")
    assert "\n".join(graph_lines(modules)) in page


def test_no_command_imports_the_runtime() -> None:
    """Commands reach the machine only through the front door, never the runtime itself."""
    files = sorted(COMMANDS.rglob("*.py"))
    offenders = {
        str(path.relative_to(COMMANDS)): found for path in files if (found := _runtime_imports(path))
    }
    assert offenders == {}
