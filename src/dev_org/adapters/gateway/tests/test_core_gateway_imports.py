"""The core's imports of the gateway layer only go down (epic #3322, issue #3454).

Each slice of the epic moves a contract the core reads into the core itself,
so the core stops naming the gateway layer. This test counts those imports
and fails when the count rises; lower ``CEILING`` when a slice removes one.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.gateway import protocol
from dev_org.model.contracts.adapter_contracts.conflict import ConflictHandOff

CORE = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org" / "core"

#: The core's imports from ``dev_org.gateway`` after the conflict hand-off
#: contract moved too (issue #3691): none are left.
CEILING = 0


def gateway_imports(core: pathlib.Path) -> list[str]:
    """Every import statement under ``core`` that reaches the gateway layer, as ``file: module``."""
    found: list[str] = []
    for path in sorted(core.rglob("*.py")):
        if "tests" in path.relative_to(core).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            found.extend(f"{path.relative_to(core)}: {name}" for name in _modules(node))
    return [entry for entry in found if entry.split(": ", 1)[1].startswith("dev_org.adapters.gateway")]


def _modules(node: ast.AST) -> list[str]:
    """The modules one import statement names, or nothing for another node."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [node.module]
    return []


def test_the_core_imports_of_the_gateway_only_go_down() -> None:
    """The count stays at or below its ceiling, and the ceiling is lowered once it drops."""
    found = gateway_imports(CORE)
    assert len(found) <= CEILING, "a new core import of the gateway layer: " + ", ".join(found)
    assert len(found) == CEILING, f"the core imports the gateway {len(found)} times now; lower CEILING"
    assert not any("adapter_contracts" in entry or "board_front" in entry for entry in found)


def test_a_new_core_import_of_the_gateway_is_counted(tmp_path: pathlib.Path) -> None:
    """A planted import, at the top or inside a type-checking block, is counted."""
    (tmp_path / "a.py").write_text("from dev_org.adapters.gateway.protocol import BoardAdapter\n")
    (tmp_path / "b.py").write_text(
        "if True:\n    import dev_org.adapters.gateway.local\nimport dev_org.foundation.state\n"
    )
    assert gateway_imports(tmp_path) == [
        "a.py: dev_org.adapters.gateway.protocol",
        "b.py: dev_org.adapters.gateway.local",
    ]


def test_the_gateway_re_exports_the_core_conflict_contract() -> None:
    """A reader of the old address gets the very contract the core defines (issue #3691)."""
    assert protocol.ConflictHandOff is ConflictHandOff
    assert "ConflictHandOff" in protocol.__all__
