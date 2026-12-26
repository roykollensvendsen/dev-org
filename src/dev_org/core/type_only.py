"""Tell a change of types and words from a change of what a file does (issue #2975).

Two texts of a Python file are read as syntax trees. Type annotations,
imports, docstrings and comments are left out of both, and what remains is
compared. A YAML file is compared without its comment and blank lines
(issue #4662). Any other file is compared line by line, because dev-org
cannot tell what its lines mean, and so is a Python file that cannot be read.

Two kinds stay in, because they can change what runs: an import whose name
the code uses, and a type that is read while the program runs.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    #: One part of a tree: its depth, the field it sits in and its value, then its line.
    Part = tuple[tuple[int, str, str], int]

#: Names that make a type do something: they carry checks, or decide which fields a dataclass has.
_ACTING_NAMES = frozenset({"Annotated", "ClassVar", "Field", "InitVar", "KW_ONLY"})

#: The base classes that never read the types of the class below them.
_PLAIN_BASES = frozenset({"Protocol", "object"})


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
    if path.endswith((".yml", ".yaml")):
        return _first_changed_yaml_line(before, after)
    return _first_changed_line(before, after)


def _first_changed_yaml_line(before: str, after: str) -> int | None:
    """The first line of ``after`` that changes more than comments and blank lines (issue #4662)."""
    old, new = _yaml_lines(before), _yaml_lines(after)
    if [text for _, text in old] == [text for _, text in new]:
        return None
    for (_, was), (line, now) in zip(old, new, strict=False):
        if was != now:
            return line
    return new[min(len(old), len(new) - 1)][0] if new else 1


def _yaml_lines(text: str) -> list[tuple[int, str]]:
    """Each line of a YAML text that is neither blank nor a whole-line comment, with its number."""
    lines = enumerate(text.splitlines(), start=1)
    return [(at, line) for at, line in lines if line.strip() and not line.strip().startswith("#")]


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
    for part, own in _walk(_stripped(ast.parse(text)), 0, ""):
        line = own or line
        parts.append((part, line))
    return parts


def _stripped(tree: ast.AST) -> ast.AST:
    """The tree without types and words; an import stays when the code that is left uses its name."""
    aliases = (node for node in ast.walk(tree) if isinstance(node, ast.alias))
    renamed = {alias.asname for alias in aliases if alias.asname and alias.name in _ACTING_NAMES}
    tree = _WithoutTypes(_ACTING_NAMES | renamed).visit(tree)
    # Twice: a type checker's block that ends up empty was the last to use TYPE_CHECKING.
    for _ in range(2):
        tree = _WithoutUnusedImports(_used_names(tree)).visit(tree)
    return tree


def _used_names(tree: ast.AST) -> set[str]:
    """Every name the tree uses, and every text in it: ``__all__`` hands names on as texts."""
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    texts = (node.value for node in ast.walk(tree) if isinstance(node, ast.Constant))
    return names | {text for text in texts if isinstance(text, str)}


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
    """Take docstrings and the types that only describe out of a tree; comments are never in it."""

    def __init__(self, acting_names: frozenset[str]) -> None:
        """Start outside any class; a type that holds one of ``acting_names`` stays."""
        self._acting_names = acting_names
        self._in_class = False
        self._base_may_read_types = False

    def visit_Module(self, node: ast.Module) -> ast.AST:
        """Drop the file's docstring."""
        return self._block(node, in_class=False)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        """Drop the class's docstring, and remember what its fields are inside.

        A base class may read the types below it, as pydantic's does to check values.
        """
        outside = self._base_may_read_types
        plain = not node.keywords and all(_is_plain_base(base) for base in node.bases)
        self._base_may_read_types = outside or not plain
        self._block(node, in_class=True)
        self._base_may_read_types = outside
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        """Drop the function's docstring and its return type."""
        node.returns = self._acting(node.returns)
        return self._block(node, in_class=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        """Drop the function's docstring and its return type."""
        node.returns = self._acting(node.returns)
        return self._block(node, in_class=False)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        """Drop a parameter's type."""
        node.annotation = self._acting(node.annotation)
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        """Drop a variable's type.

        In a class, a name with a type may be a field and one without is not
        (a dataclass), so there only which type it has is dropped.
        """
        if self._acting(node.annotation):
            return self.generic_visit(node)
        if node.value is None or self._in_class:
            node.annotation = ast.Constant(None)
            return self.generic_visit(node)
        return self.generic_visit(ast.copy_location(ast.Assign([node.target], node.value), node))

    def _acting(self, annotation: ast.expr | None) -> ast.expr | None:
        """The type when it can change what runs, and None when it only describes."""
        if annotation is None or self._base_may_read_types:
            return annotation
        return annotation if any(self._acts(part) for part in ast.walk(annotation)) else None

    def _acts(self, part: ast.AST) -> bool:
        """Whether this part of a type is a call or an acting name, also inside a type written as text."""
        match part:
            case ast.Call():
                return True
            case ast.Name(id=name) | ast.Attribute(attr=name):
                return name in self._acting_names
            case ast.Constant(value=str(text)):
                return "(" in text or not self._acting_names.isdisjoint(re.findall(r"\w+", text))
        return False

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


def _is_plain_base(base: ast.expr) -> bool:
    """Whether a base class is ``object`` or ``Protocol``, also as ``typing.Protocol`` or ``Protocol[T]``."""
    named = base.value if isinstance(base, ast.Subscript) else base
    match named:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _PLAIN_BASES
    return False


class _WithoutUnusedImports(ast.NodeTransformer):
    """Take out each import whose name the code never uses, so only a type can have named it."""

    def __init__(self, used: set[str]) -> None:
        """``used`` holds the names the code uses."""
        self._used = used

    def visit_Import(self, node: ast.Import) -> list[ast.Import]:
        """Keep the used names, one import each, so how they were grouped does not count."""
        kept = [alias for alias in node.names if self._counts(alias, alias.name.partition(".")[0])]
        return [ast.copy_location(ast.Import([alias]), node) for alias in kept]

    def visit_ImportFrom(self, node: ast.ImportFrom) -> list[ast.ImportFrom]:
        """Keep the used names, one import each, so how they were grouped does not count."""
        kept = [alias for alias in node.names if self._counts(alias, alias.name)]
        return [ast.copy_location(ast.ImportFrom(node.module, [alias], node.level), node) for alias in kept]

    def visit_If(self, node: ast.If) -> ast.AST | None:
        """Drop a block that only imported names for the type checker."""
        self.generic_visit(node)
        for_types = isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
        return None if for_types and not node.body and not node.orelse else node

    def _counts(self, alias: ast.alias, name: str) -> bool:
        """Whether code may use what this import brings in, here or in a file that takes it from here.

        ``import *`` hides its names, and ``import x as x`` marks a name that is handed on.
        """
        return (alias.asname or name) in self._used or alias.name in {"*", alias.asname}


__all__ = ["first_real_change"]
