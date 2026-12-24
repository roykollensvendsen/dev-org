"""Keeps a moved symbol's type-only imports type-only (issue #3759).

rope moves a function with the imports it uses, but an import the source held
under ``if TYPE_CHECKING:`` lands in the target as a normal import, often one
from the source module itself. :func:`type_only_imports` reads those imports
from the source before the move; :func:`restore` then takes each such name out
of the target's normal imports and puts the source's import back under
``if TYPE_CHECKING:``.
"""

from __future__ import annotations

import ast

_GUARD = "if TYPE_CHECKING:"
_TYPING = "from typing import TYPE_CHECKING"


def _is_guard(node: ast.stmt) -> bool:
    """True for a top-level ``if TYPE_CHECKING:`` block."""
    test = node.test if isinstance(node, ast.If) else None
    return isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"


def _bound(alias: ast.alias) -> str:
    """The name an import alias binds in the module."""
    return alias.asname or alias.name.split(".", maxsplit=1)[0]


def _one(node: ast.Import | ast.ImportFrom, alias: ast.alias) -> str:
    """The import statement that brings only ``alias`` from ``node``."""
    if isinstance(node, ast.Import):
        return ast.unparse(ast.Import(names=[alias]))
    return ast.unparse(ast.ImportFrom(module=node.module, names=[alias], level=node.level))


def _imports(body: list[ast.stmt]) -> list[ast.Import | ast.ImportFrom]:
    """The import statements directly in ``body``."""
    return [node for node in body if isinstance(node, (ast.Import, ast.ImportFrom))]


def type_only_imports(text: str) -> dict[str, str]:
    """Each name ``text`` imports under ``if TYPE_CHECKING:``, with the statement that imports it."""
    found: dict[str, str] = {}
    blocks = [node for node in ast.parse(text).body if isinstance(node, ast.If) and _is_guard(node)]
    for block in blocks:
        for node in _imports(block.body):
            found |= {_bound(alias): _one(node, alias) for alias in node.names}
    return found


def bound_names(text: str) -> set[str]:
    """The names the top-level normal imports of ``text`` bind."""
    return {_bound(alias) for node in _imports(ast.parse(text).body) for alias in node.names}


def _rewritten(node: ast.Import | ast.ImportFrom, names: set[str]) -> str:
    """``node`` without the aliases that bind one of ``names``; empty when none is left."""
    kept = [alias for alias in node.names if _bound(alias) not in names]
    if not kept:
        return ""
    if isinstance(node, ast.Import):
        return ast.unparse(ast.Import(names=kept))
    return ast.unparse(ast.ImportFrom(module=node.module, names=kept, level=node.level))


def _guarded_lines(lines: list[str], tree: ast.Module, wanted: list[str]) -> list[str]:
    """``lines`` with ``wanted`` added to the first ``if TYPE_CHECKING:`` block, made when missing."""
    block = next((node for node in tree.body if _is_guard(node)), None)
    indented = [f"    {statement}" for statement in wanted]
    if block is not None:
        end = block.end_lineno or block.lineno
        return lines[:end] + indented + lines[end:]
    return _new_guard(lines, tree, indented)


def _new_guard(lines: list[str], tree: ast.Module, indented: list[str]) -> list[str]:
    """``lines`` with a new ``if TYPE_CHECKING:`` block of ``indented`` after the last import."""
    imports = _imports(tree.body)
    head = [] if "TYPE_CHECKING" in {_bound(a) for node in imports for a in node.names} else [_TYPING]
    at = (imports[-1].end_lineno or 0) if imports else 0
    return [*lines[:at], *head, "", _GUARD, *indented, *lines[at:]]


def restore(text: str, type_only: dict[str, str], held: set[str]) -> str:
    """``text`` with each name of ``type_only`` that ``held`` lacked moved back under ``if TYPE_CHECKING:``.

    ``held`` is what the target imported before the move; a name it already
    imported normally stays as it is.
    """
    tree = ast.parse(text)
    names = {_bound(alias) for node in _imports(tree.body) for alias in node.names} & (set(type_only) - held)
    if not names:
        return text
    lines = text.splitlines()
    for node in sorted(_imports(tree.body), key=lambda n: n.lineno, reverse=True):
        if any(_bound(alias) in names for alias in node.names):
            new = _rewritten(node, names)
            lines[node.lineno - 1 : node.end_lineno] = [new] if new else []
    out = _guarded_lines(lines, ast.parse("\n".join(lines)), [type_only[name] for name in sorted(names)])
    return "\n".join(out) + "\n"
