"""Six commands take their board reads from the owners, not the service (issue #4108).

The service is the most leaned-on module in dev-org. These commands used
to import all of it for names that are aliases or small helpers, so a
change to the service reached them all. Each now imports the owner of the
name it uses, and these tests keep it that way.
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.service.hosts import board_wiring

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"

FREED = (
    "entries/commands/audit/board_pass.py",
    "entries/commands/issue_check.py",
    "entries/commands/check/__init__.py",
    "entries/commands/work/evidence_split.py",
    "entries/commands/ready_check.py",
    "service/board/scenario_wiring.py",
)


def _imported(node: ast.AST) -> set[str]:
    """The dotted names one import statement brings in, ``from a import b`` as ``a.b``."""
    if isinstance(node, ast.Import):
        return {alias.name for alias in node.names}
    if isinstance(node, ast.ImportFrom):
        return {node.module or "", *(f"{node.module}.{alias.name}" for alias in node.names)}
    return set()


def _imports_service(path: Path) -> bool:
    """Whether the module at ``path`` imports ``dev_org.service.loop.service`` in any form."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any("dev_org.service.loop.service" in _imported(node) for node in ast.walk(tree))


def test_the_six_commands_do_not_import_the_service() -> None:
    importers = [name for name in FREED if _imports_service(SRC / name)]
    assert importers == []


def test_the_service_importers_leave_out_the_six_commands() -> None:
    every = {str(path.relative_to(SRC)) for path in SRC.rglob("*.py") if _imports_service(path)}
    assert every.isdisjoint(FREED)


def test_the_board_wiring_owns_the_three_moved_helpers() -> None:
    for name in ("install_hooks", "closed_states_reader", "expert_lines_reader"):
        assert callable(getattr(board_wiring, name))
        assert name in board_wiring.__all__
