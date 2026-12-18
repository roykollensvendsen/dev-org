"""The Python language adapter of the quality measure (ADR-DEV-040, issue #1686).

It reads each Python file with ``ast`` into the neutral facts of
:mod:`dev_org.agents.protocol`: the file's lines, every function with its
length, body length, cyclomatic complexity counted the way radon counts it,
arguments and flag arguments, every class and whether it is abstract, and the
imports that stay inside the measured package. Type-only imports are left out.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from dev_org.agents.protocol import ClassFacts, FileFacts, FunctionFacts

if TYPE_CHECKING:
    from pathlib import Path

_BRANCHES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.Assert, ast.ExceptHandler)
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_ABSTRACT_BASES = frozenset({"ABC", "Protocol"})


def _node_complexity(node: ast.AST) -> int:
    if isinstance(node, _BRANCHES):
        extra = 1 if isinstance(node, (ast.For, ast.AsyncFor, ast.While)) and node.orelse else 0
        return 1 + extra
    if isinstance(node, ast.Try):
        return 1 if node.orelse else 0
    if isinstance(node, ast.BoolOp):
        return len(node.values) - 1
    if isinstance(node, ast.comprehension):
        return 1 + len(node.ifs)
    if isinstance(node, ast.match_case):
        return 1
    return 0


def complexity(func: ast.AST) -> int:
    """Cyclomatic complexity of one function, nested functions and classes left out, as radon counts it."""
    total = 1
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        if isinstance(node, (*_FUNCS, ast.ClassDef)):
            continue
        total += _node_complexity(node)
        stack.extend(ast.iter_child_nodes(node))
    return total


def _is_flag(arg: ast.arg, default: ast.expr | None) -> bool:
    annotated = isinstance(arg.annotation, ast.Name) and arg.annotation.id == "bool"
    return annotated or (isinstance(default, ast.Constant) and isinstance(default.value, bool))


def _arguments(func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, int]:
    spec = func.args
    positional = [*spec.posonlyargs, *spec.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(spec.defaults)) + list(spec.defaults)
    pairs = [*zip(positional, defaults, strict=True), *zip(spec.kwonlyargs, spec.kw_defaults, strict=True)]
    pairs = [(a, d) for a, d in pairs if a.arg not in ("self", "cls")]
    return len(pairs), sum(_is_flag(a, d) for a, d in pairs)


def _function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> FunctionFacts:
    first, last = node.body[0], node.body[-1]
    args, flags = _arguments(node)
    return FunctionFacts(
        name=node.name,
        lines=(node.end_lineno or node.lineno) - node.lineno + 1,
        body_lines=(last.end_lineno or last.lineno) - first.lineno + 1,
        complexity=complexity(node),
        arguments=args,
        flag_arguments=flags,
    )


def _abstract(node: ast.ClassDef) -> bool:
    bases = {b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in node.bases}
    if bases & _ABSTRACT_BASES:
        return True
    return any(
        isinstance(item, _FUNCS)
        and any(getattr(d, "id", getattr(d, "attr", "")) == "abstractmethod" for d in item.decorator_list)
        for item in node.body
    )


def _type_checking(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _from_target(node: ast.ImportFrom, pkg: list[str]) -> str:
    if not node.level:
        return node.module or ""
    base = pkg[: len(pkg) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def _imported(node: ast.AST, pkg: list[str], package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names if a.name.startswith(package + ".")]
    if isinstance(node, ast.ImportFrom):
        mod = _from_target(node, pkg)
        if mod == package or mod.startswith(package + "."):
            return [f"{mod}.{a.name}" for a in node.names]
    return []


def imports(tree: ast.AST, rel: Path, package: str) -> list[str]:
    """Each dotted name inside ``package`` the file imports, prefix left off, type-only imports left out."""
    pkg = [package, *rel.with_suffix("").parts][:-1]
    found: list[str] = []
    stack = [tree]
    while stack:
        node = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.If) and _type_checking(child):
                continue
            found += _imported(child, pkg, package)
            stack.append(child)
    return [name.removeprefix(package + ".") for name in found]


def facts(tree: ast.AST, rel: Path, package: str, lines: int) -> FileFacts:
    """The neutral facts of one parsed file."""
    return FileFacts(
        path=rel.as_posix(),
        lines=lines,
        functions=tuple(_function(n) for n in ast.walk(tree) if isinstance(n, _FUNCS)),
        classes=tuple(
            ClassFacts(n.name, _abstract(n)) for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
        ),
        imports=tuple(imports(tree, rel, package)),
    )


class PythonAdapter:
    """Reads a Python package; the measured root's folder name is the package name."""

    name = "python"

    def files(self, root: Path) -> list[Path]:
        """Every Python file under ``root``, test folders and caches left out."""
        return sorted(
            p
            for p in root.rglob("*.py")
            if "tests" not in p.relative_to(root).parts and "__pycache__" not in p.parts
        )

    def read(self, root: Path, path: Path) -> FileFacts:
        """The facts of one Python file under ``root``."""
        text = path.read_text(encoding="utf-8")
        return facts(ast.parse(text), path.relative_to(root), root.name, text.count("\n"))
