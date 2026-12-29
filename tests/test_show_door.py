"""The show command reaches the core only through its own door (issue #4039)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core import board, branches, log, show_door

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
SHOW_GATHER = SRC / "commands" / "status" / "show_gather.py"
ADAPTERS = ("dev_org.gateway", "dev_org.agents", "dev_org.providers", "dev_org.runtime")


def _imports(path: pathlib.Path) -> list[str]:
    """Every absolute module name the file imports, also inside functions and type blocks."""
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            if node.module == "dev_org.core":
                names.extend(f"dev_org.core.{alias.name}" for alias in node.names)
    return names


def _core_reaches(path: pathlib.Path) -> set[str]:
    """The core modules the file reaches, ``from dev_org.core import x`` counted as ``x``."""
    return {name for name in _imports(path) if name.startswith("dev_org.core.")}


def test_show_gather_reaches_the_core_only_through_the_show_door() -> None:
    """A direct import of the board, the journal or the branch names fails here."""
    assert _core_reaches(SHOW_GATHER) == {"dev_org.core.show_door"}


def test_the_guard_sees_a_direct_core_import(tmp_path: pathlib.Path) -> None:
    """The guard is not blind: an import past the door is counted."""
    sample = tmp_path / "sample.py"
    text = "from dev_org.core import board\nfrom dev_org.core.log import word_for\n"
    sample.write_text(text, encoding="utf-8")
    assert _core_reaches(sample) == {"dev_org.core.board", "dev_org.core.log"}


def test_the_door_hands_on_the_cores_own_objects() -> None:
    """The door holds no logic: each name is the core's object, unchanged."""
    assert show_door.BoardIssue is board.BoardIssue
    assert show_door.eligible is board.eligible
    assert show_door.open_dependencies is board.open_dependencies
    assert show_door.delivery_branch is branches.delivery_branch
    assert show_door.used_line is log.used_line
    assert show_door.format_money is log.format_money
    assert show_door.sum_costs is log.sum_costs
    assert show_door.word_for is log.word_for


def test_the_show_door_imports_no_adapter() -> None:
    """The door knows only the core (ADR-DEV-012)."""
    path = SRC / "core" / "show_door.py"
    assert [name for name in _imports(path) if name.startswith(ADAPTERS)] == []
