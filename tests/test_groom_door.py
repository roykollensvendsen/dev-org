"""The groom command reaches the core through one door (issue #3921, epic #3322).

Before, the command imported four core modules for one job, so a change
inside any of them reached it.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.plan.groom import groom_door
from dev_org.service.journal.quality_reading import complexity

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMAND = SRC / "entries" / "commands" / "work" / "groom_apply.py"
DOOR = SRC / "core" / "plan" / "groom" / "groom_door.py"


def _core_imports(path: pathlib.Path) -> set[str]:
    """Every core module the file imports, also under ``TYPE_CHECKING``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    found |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return {name for name in found if name.startswith("dev_org.core")}


def test_the_groom_command_takes_its_names_from_their_owners() -> None:
    """The command no longer goes through the door: each name comes from where it is defined."""
    assert "dev_org.core.plan.groom.groom_door" not in _core_imports(COMMAND)


def test_the_door_offers_every_name_its_importers_take_from_it() -> None:
    taken = set()
    for path in (SRC / "entries" / "commands").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        taken |= {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "dev_org.core.plan.groom.groom_door"
            for alias in node.names
        }
    assert taken <= set(groom_door.__all__)
    assert all(hasattr(groom_door, name) for name in groom_door.__all__)


def test_the_door_holds_no_function_over_complexity_three() -> None:
    tree = ast.parse(DOOR.read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    assert [node.name for node in functions if complexity(node) > 3] == []
