"""The graph commands reach the core through one door (issue #4044)."""

from __future__ import annotations

import ast
import importlib.util
import pathlib

from dev_org.core.board.store import stored_board
from dev_org.core.observe.graph import graph_door
from dev_org.model.board import board, dependency_graph
from dev_org.service.board import stored_board_wiring

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
COMMANDS = ("graph/__init__", "graph/graph_detail")
DOOR = "dev_org.core.observe.graph.graph_door"


def _submodules(node: ast.ImportFrom) -> list[str]:
    """The modules a ``from package import x`` names, wherever the layer folders nest them (ADR-DEV-047)."""
    found = []
    for alias in node.names:
        name = f"{node.module}.{alias.name}"
        try:
            spec = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            spec = None
        if spec is not None:
            found.append(name)
    return found


def _tree(name: str) -> ast.Module:
    return ast.parse((SRC / "entries" / "commands" / f"{name}.py").read_text(encoding="utf-8"))


def _core_modules(name: str) -> set[str]:
    """Every ``dev_org.core`` module the command imports, also inside functions and type checks."""
    found: set[str] = set()
    for node in ast.walk(_tree(name)):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and _submodules(node):
            found |= set(_submodules(node))
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return {module for module in found if module.startswith("dev_org.core")}


def _door_names(name: str) -> set[str]:
    nodes = [node for node in ast.walk(_tree(name)) if isinstance(node, ast.ImportFrom)]
    return {alias.name for node in nodes if node.module == DOOR for alias in node.names}


def test_graph_commands_import_no_core_module_but_the_door() -> None:
    """Neither graph command reaches past the door into another core module."""
    assert {name: _core_modules(name) for name in COMMANDS} == {name: {DOOR} for name in COMMANDS}


def test_the_door_offers_exactly_what_the_commands_use() -> None:
    """The door offers the names the two commands use, and no others."""
    used = _door_names("graph/__init__") | _door_names("graph/graph_detail")
    assert used == set(graph_door.__all__)


def test_the_door_hands_on_the_core_objects_unchanged() -> None:
    """A door name is the core's own object, so behaviour cannot drift."""
    assert graph_door.DependencyGraph is dependency_graph.DependencyGraph
    assert graph_door.circle_text is dependency_graph.circle_text
    assert graph_door.BoardIssue is board.BoardIssue
    assert graph_door.eligible is board.eligible


def test_the_stored_copy_reaches_the_graph_through_the_service_layer() -> None:
    """The stored notice and the stored graph come from the wiring, not the door (issue #6438)."""
    assert stored_board_wiring.STORED_NOTICE is stored_board.STORED_NOTICE
    assert stored_board_wiring.stored_graph([]) == ([], {})


def test_the_door_imports_no_adapter() -> None:
    """The door imports only core modules of earlier domains, never an adapter (ADR-DEV-012, ADR-DEV-047)."""
    tree = ast.parse((SRC / "core" / "observe" / "graph" / "graph_door.py").read_text(encoding="utf-8"))
    modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    assert {module for module in modules if module != "__future__"} == {
        "dev_org.model.board.board",
        "dev_org.model.board.dependency_graph",
    }
