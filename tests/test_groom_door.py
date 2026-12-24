"""The groom command reaches the core through one door (issue #3921, epic #3322).

Before, the command imported four core modules for one job, so a change
inside any of them reached it.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core import groom_door
from dev_org.quality_reading import complexity

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMAND = SRC / "commands" / "groom_apply.py"
DOOR = SRC / "core" / "groom_door.py"


def _core_imports(path: pathlib.Path) -> set[str]:
    """Every core module the file imports, also under ``TYPE_CHECKING``."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    found |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return {name for name in found if name.startswith("dev_org.core")}


def test_the_groom_command_uses_only_the_groom_door() -> None:
    """Only the groom door, and the flow door for marking a blocker ready (issue #3917)."""
    assert _core_imports(COMMAND) == {"dev_org.core.groom_door", "dev_org.core.flow_door"}


def test_the_door_offers_every_name_the_command_takes_from_it() -> None:
    tree = ast.parse(COMMAND.read_text(encoding="utf-8"))
    taken = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "dev_org.core.groom_door"
        for alias in node.names
    }
    assert taken <= set(groom_door.__all__)
    assert all(hasattr(groom_door, name) for name in groom_door.__all__)


def test_the_door_holds_no_function_over_complexity_three() -> None:
    tree = ast.parse(DOOR.read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
    assert [node.name for node in functions if complexity(node) > 3] == []
