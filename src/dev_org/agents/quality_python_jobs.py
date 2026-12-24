"""Read Python files into the neutral facts the job signs need (issue #1697).

Each top-level function and each method becomes a unit with the names it
shares: the module variables and functions it uses, the fields of its class
it touches (``self.x``), and its own name, so that calling another unit or
using the same variable joins the two.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from dev_org.core.adapter_contracts.language import Unit

if TYPE_CHECKING:
    from pathlib import Path

_Func = ast.FunctionDef | ast.AsyncFunctionDef


def _module_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.ImportFrom):
            names |= _from_names(node)
    return names


def _from_names(node: ast.ImportFrom) -> set[str]:
    """The names taken from another file, so the core can join a caller to it (issue #2574)."""
    return {a.name for a in node.names if a.asname is None and a.name != "*"}


def _unit(func: _Func, own: str, cls: str | None, module_names: set[str]) -> Unit:
    shares = {own}
    for sub in ast.walk(func):
        if isinstance(sub, ast.Name) and sub.id in module_names:
            shares.add(sub.id)
        elif (
            cls
            and isinstance(sub, ast.Attribute)
            and isinstance(sub.value, ast.Name)
            and sub.value.id == "self"
        ):
            shares.add(f"{cls}.{sub.attr}")
    lines = (func.end_lineno or func.lineno) - func.lineno + 1
    return Unit(own, lines, frozenset(shares))


def units(tree: ast.Module) -> list[Unit]:
    """The functions and methods of one parsed file, with what each shares."""
    names = _module_names(tree)
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(_unit(node, node.name, None, names))
        elif isinstance(node, ast.ClassDef):
            methods = (i for i in node.body if isinstance(i, (ast.FunctionDef, ast.AsyncFunctionDef)))
            out.extend(_unit(m, f"{node.name}.{m.name}", node.name, names) for m in methods)
    return out


def file_units(root: Path, paths: list[Path]) -> dict[str, list[Unit]]:
    """The units of each file, keyed by its path under ``root``."""
    return {str(p.relative_to(root)): units(ast.parse(p.read_text(encoding="utf-8"))) for p in paths}


def job_sentence(root: Path, module: str) -> str:
    """The module's job sentence: its AGENTS.md "Responsibility" line, else its docstring's first line."""
    place = root.joinpath(*module.split("."))
    if place.is_dir():
        agents = place / "AGENTS.md"
        lines = agents.read_text(encoding="utf-8").splitlines() if agents.is_file() else []
        for line in lines:
            text = line.lstrip("#*- ")
            if text.lower().startswith("responsibility"):
                return text.split(":", 1)[-1].strip()
        file = place / "__init__.py"
    else:
        file = place.with_suffix(".py")
    if not file.is_file():
        return ""
    doc = (ast.get_docstring(ast.parse(file.read_text(encoding="utf-8"))) or "").strip()
    return doc.splitlines()[0] if doc else ""
