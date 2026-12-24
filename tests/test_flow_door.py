"""The flow commands reach the flow watch through one door (issue #3917)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core import flow_door
from dev_org.core.flow import diagnosis, rate

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMANDS = ("diagnose", "evidence_split", "flow_hourly", "flow_lessons", "flow_pace", "flow", "groom_apply")
DOOR = "dev_org.core.flow_door"
# The groom command takes its ready marking through the groom door, which takes it from here (issue #3921).
GROOM_DOOR = SRC / "core" / "groom_door.py"


def _imports_in(path: pathlib.Path) -> list[ast.ImportFrom]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def _from_imports(name: str) -> list[ast.ImportFrom]:
    """Every ``from ... import`` in the command, also inside functions."""
    return _imports_in(SRC / "commands" / f"{name}.py")


def _taken_from_the_door(nodes: list[ast.ImportFrom]) -> set[str]:
    return {alias.name for node in nodes if node.module == DOOR for alias in node.names}


def _door_names(name: str) -> set[str]:
    """The names the command takes from the door, or through the groom door that takes them from it."""
    found = _taken_from_the_door(_from_imports(name))
    if name == "groom_apply":
        found |= _taken_from_the_door(_imports_in(GROOM_DOOR))
    return found


def _modules(name: str) -> list[str]:
    """Every absolute module name the command imports."""
    tree = ast.parse((SRC / "commands" / f"{name}.py").read_text(encoding="utf-8"))
    found = [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    return found + [node.module for node in _from_imports(name) if node.module]


def _reaches_the_flow_package(module: str) -> bool:
    return module == "dev_org.core.flow" or module.startswith("dev_org.core.flow.")


def test_no_flow_command_imports_the_flow_package() -> None:
    """None of the seven commands reaches past the door into the flow watch."""
    reaching = {name: [m for m in _modules(name) if _reaches_the_flow_package(m)] for name in COMMANDS}
    assert {name: found for name, found in reaching.items() if found} == {}


def test_every_flow_command_goes_through_the_door() -> None:
    """Each of the seven commands takes what it reads of the flow watch from the door."""
    assert [name for name in COMMANDS if not _door_names(name)] == []


def test_the_door_offers_exactly_what_the_commands_use() -> None:
    """The door offers the names the seven commands use, and no others."""
    used: set[str] = set()
    for name in COMMANDS:
        used |= _door_names(name)
    assert used == set(flow_door.__all__)


def test_the_door_hands_on_the_flow_watch_objects_unchanged() -> None:
    """A door name is the flow watch's own object, so behaviour cannot drift."""
    assert flow_door.diagnose is diagnosis.diagnose
    assert flow_door.rate is rate
    assert flow_door.DROPPED is rate.DROPPED
