"""The commands' machines door holds its own names and passes none on (issue #4185).

The decision of 25 December (issue #4060) found that a door which only
re-exports an adapter's names helps nothing. These tests pin that the core's
machines door defines every name it offers, and that no module anywhere only
re-exports names from the machines layer.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from tests.test_architecture import MACHINES, SRC

if TYPE_CHECKING:
    from pathlib import Path

DOOR = SRC / "model" / "machines" / "machines_door.py"


def _from_machines(node: ast.stmt) -> bool:
    """Whether ``node`` imports from the machines layer."""
    if isinstance(node, ast.ImportFrom):
        return any((node.module or "").startswith(package) for package in MACHINES)
    return isinstance(node, ast.Import) and any(alias.name.startswith(MACHINES) for alias in node.names)


def _only_re_exports(path: Path) -> bool:
    """Whether ``path`` holds machines imports and nothing of its own but a docstring or ``__all__``."""
    body = ast.parse(path.read_text()).body
    own = [node for node in body if not isinstance(node, ast.Expr | ast.Import | ast.ImportFrom | ast.Assign)]
    return not own and any(_from_machines(node) for node in body)


def test_the_machines_door_defines_every_name_it_offers() -> None:
    tree = ast.parse(DOOR.read_text())
    passed_on = [ast.dump(node) for node in tree.body if _from_machines(node)]
    assert passed_on == [], f"the machines door re-exports adapter names: {passed_on}"


def _outside_the_machines(path: Path) -> bool:
    """Whether ``path`` lies outside the machines layer's own packages, which sit in their layer folder."""
    dotted = ".".join(("dev_org", *path.relative_to(SRC).with_suffix("").parts))
    return not any(dotted == package or dotted.startswith(package + ".") for package in MACHINES)


def test_no_module_outside_the_machines_only_re_exports_them() -> None:
    files = [path for path in sorted(SRC.rglob("*.py")) if _outside_the_machines(path)]
    found = [str(path.relative_to(SRC)) for path in files if _only_re_exports(path)]
    assert found == [], f"a pass-through module re-exports the machines layer: {found}"
