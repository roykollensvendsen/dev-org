"""Every git or gh call dev-org makes carries a time limit (DEL-R51).

A git or gh call with no time limit can hang the loop for hours, as the gh
keyring hang of epic #481 did. This test reads ``src/dev_org`` with ``ast``
and fails on any subprocess call that runs ``git`` or ``gh`` without a
``timeout``, naming the file and line, so a new un-timed call is caught when
it is written and never only when a night stops.
"""

from __future__ import annotations

import ast
import pathlib
import subprocess

import pytest

from dev_org.gateway import gh_run

ROOT = pathlib.Path(__file__).parent.parent
SRC = ROOT / "src" / "dev_org"

#: The ``subprocess`` module functions that run a command to completion.
_SUBPROCESS_CALLS = {"run", "call", "check_call", "check_output"}

#: The git and gh executables, as the code names them.
_GIT_GH = {"git", "gh"}


def _subprocess_aliases(tree: ast.AST) -> set[str]:
    """The module's names that refer to ``subprocess`` (``subprocess`` and ``sp``)."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(alias.name == "subprocess" for alias in node.names):
            names.update(alias.asname or alias.name for alias in node.names if alias.name == "subprocess")
    return names


def _command_of(call: ast.Call) -> ast.AST | None:
    """The command (the first positional argument) of a subprocess call, or None."""
    if call.args:
        return call.args[0]
    for keyword in call.keywords:
        if keyword.arg in ("args", "cmd"):
            return keyword.value
    return None


def _literal(value: ast.AST) -> str | None:
    """The string a constant names, or None."""
    return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None


def _which_target(call: ast.Call) -> str | None:
    """The git/gh name a ``shutil.which("git")``-style call asks for, else None."""
    if not isinstance(call.func, ast.Attribute) or call.func.attr != "which":
        return None
    if len(call.args) != 1:
        return None
    value = _literal(call.args[0])
    return value if value in _GIT_GH else None


def _literal_executable(list_node: ast.AST) -> str | None:
    """The executable a literal command list names, or None.

    Handles ``["git", ...]``, ``["gh", ...]`` and ``["/usr/bin/env", "git", ...]``.
    """
    if not isinstance(list_node, (ast.List, ast.Tuple)) or not list_node.elts:
        return None
    first = list_node.elts[0]
    value = _literal(first)
    if value in _GIT_GH:
        return value
    if value == "/usr/bin/env" and len(list_node.elts) > 1:
        return _literal(list_node.elts[1])
    return None


def _call_executable(expression: ast.Call, helpers: dict[str, str]) -> str | None:
    """The executable a call expression names: ``shutil.which`` or a helper."""
    target = _which_target(expression)
    if target is not None:
        return target
    name = expression.func.id if isinstance(expression.func, ast.Name) else None
    if isinstance(expression.func, ast.Attribute) and isinstance(expression.func.value, ast.Name):
        name = expression.func.attr
    return helpers.get(name) if name is not None else None


def _executable_of(expression: ast.AST, bound: dict[str, str], helpers: dict[str, str]) -> str | None:
    """The git/gh executable ``expression`` names, or None when it is not one."""
    if isinstance(expression, ast.Name):
        return bound.get(expression.id)
    if isinstance(expression, ast.Call):
        return _call_executable(expression, helpers)
    if isinstance(expression, ast.Attribute) and isinstance(expression.value, ast.Name):
        return bound.get(f"self.{expression.attr}")
    if isinstance(expression, (ast.List, ast.Tuple)):
        literal = _literal_executable(expression)
        if literal is not None:
            return literal
        if expression.elts:
            return _executable_of(expression.elts[0], bound, helpers)
    return None


def _assigned_target(statement: ast.Assign, bound: dict[str, str]) -> str | None:
    """The git/gh executable an assignment's right side names, or None."""
    value = statement.value
    if isinstance(value, ast.Call):
        target = _which_target(value)
    elif isinstance(value, ast.Constant) and isinstance(value.value, str):
        target = value.value
    elif isinstance(value, ast.Name):
        target = bound.get(value.id)
    elif isinstance(value, ast.BoolOp) and isinstance(value.op, ast.Or):
        target = _literal(value.values[-1])
    else:
        target = None
    return target if target in _GIT_GH else None


def _record(target_name: ast.AST, target: str, bound: dict[str, str]) -> None:
    """Bind a name (or ``self.x``) to its git/gh executable."""
    if isinstance(target_name, ast.Name):
        bound[target_name.id] = target
    elif isinstance(target_name, ast.Attribute) and isinstance(target_name.value, ast.Name):
        bound[f"self.{target_name.attr}"] = target


def _helper_returned(node: ast.FunctionDef) -> str | None:
    """The git/gh executable a ``_git_bin``-style function returns, or None."""
    for statement in ast.walk(node):
        if isinstance(statement, ast.Return) and isinstance(statement.value, ast.Call):
            target = _which_target(statement.value)
            if target is not None:
                return target
    return None


def _bindings(tree: ast.AST) -> tuple[dict[str, str], dict[str, str]]:
    """The module's name->executable and helper->executable maps.

    A name is bound to git/gh when it is assigned ``shutil.which("git")`` (or
    ``"gh"``), a literal ``"git"``/``"gh"``, or a ``_git_bin``-style helper.
    ``self.x`` in an ``__init__`` is kept as ``self.x`` so a command list that
    names it resolves. A helper is one that returns ``shutil.which(...)``.
    """
    bound: dict[str, str] = {}
    helpers: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            returned = _helper_returned(node)
            if returned is not None and (node.name.startswith("_") or node.name in ("git", "gh")):
                helpers[node.name] = returned
            continue
        if isinstance(node, ast.Assign):
            target = _assigned_target(node, bound)
            if target is not None:
                for target_name in node.targets:
                    _record(target_name, target, bound)
    return bound, helpers


def _has_timeout(call: ast.Call) -> bool:
    return any(keyword.arg == "timeout" for keyword in call.keywords)


def _find_untimed(source: str, path: pathlib.Path) -> list[str]:
    """The ``file:line`` of each git/gh subprocess call in ``source`` without a timeout."""
    tree = ast.parse(source, filename=str(path))
    aliases = _subprocess_aliases(tree)
    bound, helpers = _bindings(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in _SUBPROCESS_CALLS:
            continue
        base = node.func.value
        if not isinstance(base, ast.Name) or base.id not in aliases:
            continue
        command = _command_of(node)
        if command is None:
            continue
        if _executable_of(command, bound, helpers) not in _GIT_GH:
            continue
        if not _has_timeout(node):
            found.append(f"{path.name}:{node.lineno}")
    return found


def test_every_git_or_gh_call_has_a_time_limit() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        offenders.extend(_find_untimed(source, path))
    assert not offenders, (
        "every git or gh call must carry a time limit (DEL-R51); these run "
        "without one: " + ", ".join(offenders)
    )


def test_a_call_that_sleeps_past_its_limit_is_stopped() -> None:
    """A call that runs past its limit ends as an error its caller already handles.

    The shared ``gh`` runner runs whatever command it is given, so a command
    that sleeps past the limit raises the ``subprocess.TimeoutExpired`` the
    callers already handle, instead of waiting on it forever.
    """
    with pytest.raises(subprocess.TimeoutExpired):
        gh_run.run_gh(["sh", "-c", "sleep 5"], timeout=0.1)
