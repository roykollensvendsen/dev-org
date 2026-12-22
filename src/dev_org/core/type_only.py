"""Tell a change of types and words from a change of what a file does (issue #2975).

Two texts of a Python file are read as syntax trees. Type annotations,
imports, docstrings and comments are left out of both, and what remains is
compared. Any other file is compared line by line, because dev-org cannot
tell what its lines mean, and so is a Python file that cannot be read.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    #: One part of a tree: its depth, the field it sits in and its value, then its line.
    Part = tuple[tuple[int, str, str], int]


def first_real_change(path: str, before: str, after: str) -> int | None:
    """The first line of ``after`` that changes more than types and words; None when none does.

    Where code was only taken away, it is a line beside the gap.
    """
    if path.endswith(".py"):
        try:
            old, new = _parts(before), _parts(after)
        except SyntaxError, ValueError, RecursionError:
            return _first_changed_line(before, after)
        return _first_changed_part(old, new)
    return _first_changed_line(before, after)


def _first_changed_line(before: str, after: str) -> int | None:
    """The first line of ``after`` that differs at all; None when the texts are equal."""
    if before == after:
        return None
    old, new = before.splitlines(), after.splitlines()
    same = next(
        (at for at, (a, b) in enumerate(zip(old, new, strict=False)) if a != b), min(len(old), len(new))
    )
    return max(1, min(same + 1, len(new)))


def _first_changed_part(old: list[Part], new: list[Part]) -> int | None:
    """The line of the first part of ``new`` that differs from ``old``; None when all are equal."""
    for (was, _), (now, line) in zip(old, new, strict=False):
        if was != now:
            return line
    if len(old) == len(new):
        return None
    return new[min(len(old), len(new) - 1)][1]


def _parts(text: str) -> list[Part]:
    """Every part of the file's tree that is left without types and words, in reading order.

    A part with no line of its own, such as an operator, has the line last read.
    """
    line, parts = 1, []
    for part, own in _walk(_WithoutTypes().visit(ast.parse(text)), 0, ""):
        line = own or line
        parts.append((part, line))
    return parts


def _walk(value: object, depth: int, name: str) -> Iterator[tuple[tuple[int, str, str], int | None]]:
    """One value of the tree and all below it, each with its own line when it has one."""
    if isinstance(value, list):
        for item in value:
            yield from _walk(item, depth, name)
    elif isinstance(value, ast.AST):
        yield (depth, name, type(value).__name__), getattr(value, "lineno", None)
        for field, child in ast.iter_fields(value):
            yield from _walk(child, depth + 1, field)
    else:
        yield (depth, name, repr(value)), None


class _WithoutTypes(ast.NodeTransformer):
    """Take type annotations, imports and docstrings out of a tree; comments are never in it."""

    def __init__(self) -> None:
        """Start outside any class."""
        self._in_class = False

    def visit_Import(self, node: ast.Import) -> None:
        """Drop an import."""

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """Drop an import."""

    def visit_Module(self, node: ast.Module) -> ast.AST:
        """Drop the file's docstring."""
        return self._block(node, in_class=False)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        """Drop the class's docstring, and remember that its fields are inside a class."""
        return self._block(node, in_class=True)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        """Drop the function's docstring and its return type."""
        node.returns = None
        return self._block(node, in_class=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        """Drop the function's docstring and its return type."""
        node.returns = None
        return self._block(node, in_class=False)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        """Drop a parameter's type."""
        node.annotation = None
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        """Drop a variable's type.

        In a class, a name with a type may be a field and one without is not
        (a dataclass), so there only which type it has is dropped.
        """
        if node.value is None or self._in_class:
            node.annotation = ast.Constant(None)
            return self.generic_visit(node)
        return self.generic_visit(ast.copy_location(ast.Assign([node.target], node.value), node))

    def visit_If(self, node: ast.If) -> ast.AST | None:
        """Drop a block that only imports names for the type checker."""
        self.generic_visit(node)
        for_types = isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
        return None if for_types and not node.body and not node.orelse else node

    def _block(
        self, node: ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef, *, in_class: bool
    ) -> ast.AST:
        """The node without its docstring, with everything inside it visited."""
        if ast.get_docstring(node, clean=False) is not None:
            del node.body[0]
        outside, self._in_class = self._in_class, in_class
        self.generic_visit(node)
        self._in_class = outside
        return node


__all__ = ["first_real_change"]
