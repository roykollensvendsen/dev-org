"""The quality command knows only the adapter contract; its wiring names the adapters (issue #3377)."""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
AGENTS = "dev_org.agents"
CONTRACT = "dev_org.agents.protocol"


def _from_names(node: ast.ImportFrom) -> set[str]:
    """``from dev_org.agents import x`` names the module ``x``; any other ``from`` names its module."""
    if node.module == AGENTS:
        return {f"{AGENTS}.{alias.name}" for alias in node.names}
    return {node.module or ""}


def _imported(path: Path) -> set[str]:
    """Every module ``path`` imports, at the top or inside a function."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names |= _from_names(node)
    return names


def _agents_modules(path: Path) -> set[str]:
    """The ``dev_org.agents`` modules ``path`` imports, other than the contract."""
    inside = {n for n in _imported(path) if n == AGENTS or n.startswith(AGENTS + ".")}
    return {n for n in inside if n != CONTRACT and not n.startswith(CONTRACT + ".")}


def test_the_quality_command_imports_no_agents_module_but_the_contract() -> None:
    assert _agents_modules(SRC / "commands" / "quality.py") == set()


def test_the_wiring_is_where_the_concrete_adapters_are_named() -> None:
    named = _agents_modules(SRC / "commands" / "quality_wiring.py")
    assert {"dev_org.agents.quality_python", "dev_org.agents.quality_rust"} <= named
