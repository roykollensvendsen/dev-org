"""The quality command imports no adapter; its service-layer door names them (issue #3377, issue #3600)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org import quality_reading
from dev_org.commands import quality_wiring

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
AGENTS = "dev_org.agents"


def _from_names(node: ast.ImportFrom) -> set[str]:
    """``from dev_org import x`` names the module ``x``, as from the agents; any other names its module."""
    if node.module in ("dev_org", AGENTS):
        return {f"{node.module}.{alias.name}" for alias in node.names}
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
    """The ``dev_org.agents`` modules ``path`` imports, the contract among them."""
    return {n for n in _imported(path) if n == AGENTS or n.startswith(AGENTS + ".")}


def test_neither_quality_command_file_imports_the_agents() -> None:
    """Issue #3600 AC2: the command and its old wiring reach the engines through the door."""
    for name in ("quality.py", "quality_wiring.py"):
        path = SRC / "commands" / name
        assert _agents_modules(path) == set(), name
        assert "dev_org.quality_reading" in _imported(path), name


def test_the_old_wiring_only_hands_on_the_doors_names() -> None:
    for name in quality_wiring.__all__:
        assert getattr(quality_wiring, name) is getattr(quality_reading, name)
    body = ast.parse((SRC / "commands" / "quality_wiring.py").read_text(encoding="utf-8")).body
    assert not [node for node in body if isinstance(node, (ast.FunctionDef, ast.ClassDef))]


def test_the_door_is_where_the_concrete_adapters_are_named() -> None:
    named = _agents_modules(SRC / "quality_reading.py")
    assert {"dev_org.agents.quality_python", "dev_org.agents.quality_rust"} <= named
