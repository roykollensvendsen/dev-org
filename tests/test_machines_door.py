"""The commands ask one door about machines, never the machines layer (issue #3502)."""

from __future__ import annotations

import ast
from pathlib import Path

import dev_org
from dev_org import machines_door
from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure
from dev_org.core.quality import profile as quality_profile
from dev_org.providers import jobs, spend
from dev_org.runtime import capacity, disk_guard

SOURCE = Path(dev_org.__file__).parent
#: The packages the quality profile files under the machines layer.
MACHINES = tuple(name for name, layer in quality_profile.CLEAN.members.items() if layer == "machines")
#: The commands that ask the door.
DOOR_USERS = ("flow", "sandbox", "work")


def _imports(path: Path) -> set[str]:
    """Every name ``path`` imports, with ``from a import b`` read as ``a.b``."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def machines_imports(folder: Path) -> list[str]:
    """Each import of a machines package by a file under ``folder``."""
    prefixes = tuple(f"dev_org.{name}." for name in MACHINES)
    found = []
    for path in sorted(folder.rglob("*.py")):
        found += [
            f"{path.name}: {name}" for name in sorted(_imports(path)) if f"{name}.".startswith(prefixes)
        ]
    return found


def test_no_command_imports_the_machines_layer() -> None:
    """AC1: no command imports the providers or the runtime, and the three users ask the door."""
    assert set(MACHINES) == {"providers", "runtime"}
    assert machines_imports(SOURCE / "commands") == []
    for name in DOOR_USERS:
        imports = _imports(SOURCE / "commands" / f"{name}.py")
        assert any(i.startswith("dev_org.machines_door.") for i in imports), name


def test_the_guard_catches_a_command_that_imports_the_machines_layer(tmp_path: Path) -> None:
    """AC3: a command that imports a machines package again is named."""
    (tmp_path / "late.py").write_text(
        "from dev_org.runtime.capacity import machine_places\n", encoding="utf-8"
    )
    (tmp_path / "ok.py").write_text("from dev_org.machines_door import machine_places\n", encoding="utf-8")
    assert machines_imports(tmp_path) == ["late.py: dev_org.runtime.capacity.machine_places"]


def test_the_door_hands_on_the_machines_own_operations() -> None:
    """AC2: each name at the door is the machines layer's own object, nothing rebuilt."""
    assert machines_door.machine_places is capacity.machine_places
    assert machines_door.with_draining is capacity.with_draining
    assert machines_door.InFlight is capacity.InFlight
    assert machines_door.disk_guard is disk_guard.disk_guard
    assert machines_door.run_job is jobs.run_job
    assert machines_door.SpendGuard is spend.SpendGuard


def test_the_machines_door_sits_in_the_service_layer() -> None:
    """AC2/AC3: the door is composition, and the commands hold no shortcut into the machines."""
    assert quality_profile.CLEAN.members["machines_door"] == "service"
    doc = measure.measure(SOURCE, adapter=PythonAdapter())
    door = next(m for m in doc["modules"] if m["module"] == "machines_door")
    assert (door["layer"], door["upward_imports"]) == ("service", 0)
    commands = [m for m in doc["modules"] if m["module"].startswith("commands.")]
    assert commands
    assert not [s for m in commands for s in m.get("shortcut_lines") or () if s["to"] in MACHINES]
