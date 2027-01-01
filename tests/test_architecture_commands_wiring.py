"""One guard: the commands' wiring hands in typed parts, never a module (issue #6316).

On 31.12 a cut handed the commands a whole module object and let them read
concrete classes from it by name. The import line was gone, but each command
still named every concrete class, only untyped, and the measure did not move.

This test reads ``src/dev_org/entries/commands/wiring.py`` and refuses a function that
takes or returns ``types.ModuleType`` or ``Any``. The way to hand the commands
something is a small typed bundle of parts, as ``AttemptParts`` does. The
allow list holds today's delivery wiring hand-in and may only shrink: an entry
whose function no longer uses a refused type fails the test until removed.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).parent.parent
WIRING = ROOT / "src" / "dev_org" / "entries" / "commands" / "wiring.py"

#: The type names a hand-in to the commands may not use.
REFUSED_TYPES = frozenset({"ModuleType", "Any"})

#: Today's delivery wiring hand-in (issue #5403), still a whole module. It may
#: only shrink: replace it with typed parts and remove the names here.
ALLOWED = frozenset({"hand_in", "delivery_wiring"})

PATTERN = (
    "hand the commands a typed bundle of parts instead, as "
    "dev_org.service.loop.loop_control.start.AttemptParts does with hand_in_attempt_parts"
)


def _names_in(annotation: ast.expr | None) -> set[str]:
    """Every bare or dotted name an annotation mentions, string annotations included."""
    if annotation is None:
        return set()
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        return _names_in(ast.parse(annotation.value, mode="eval").body)
    found: set[str] = set()
    for node in ast.walk(annotation):
        if isinstance(node, ast.Name):
            found.add(node.id)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
    return found


def _annotations(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.expr | None]:
    """The return annotation and every argument's annotation of ``function``."""
    arguments = function.args
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    every += [extra for extra in (arguments.vararg, arguments.kwarg) if extra is not None]
    return [function.returns, *[argument.annotation for argument in every]]


def refused_functions(source: str) -> dict[str, set[str]]:
    """Each function in ``source`` that takes or returns a refused type, with the types."""
    refused: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        used: set[str] = set()
        for annotation in _annotations(node):
            used |= _names_in(annotation) & REFUSED_TYPES
        if used:
            refused[node.name] = used
    return refused


def refusals(source: str, path: str, allowed: frozenset[str]) -> list[str]:
    """One message per refused function not on ``allowed``, naming the file and function."""
    found = refused_functions(source)
    return [
        f"{path}::{name} takes or returns {', '.join(sorted(found[name]))}; {PATTERN}"
        for name in sorted(set(found) - allowed)
    ]


def test_command_wiring_hands_in_no_module_object_or_any() -> None:
    """No function in the commands' wiring takes or returns a module object or ``Any``."""
    path = str(WIRING.relative_to(ROOT))
    problems = refusals(WIRING.read_text(encoding="utf-8"), path, ALLOWED)
    assert not problems, "\n".join(problems)


def test_wiring_allow_list_only_shrinks() -> None:
    """Every allowed name still uses a refused type, so a fixed one must leave the list."""
    stale = ALLOWED - set(refused_functions(WIRING.read_text(encoding="utf-8")))
    assert not stale, f"remove from ALLOWED, they no longer hand in a module: {sorted(stale)}"


def test_refusal_names_file_function_and_typed_parts_pattern() -> None:
    """A new module hand-in is refused with its file, its function and ``AttemptParts``."""
    source = (
        "import types\nfrom typing import Any\n"
        "def hand_in_engines(engines: types.ModuleType) -> None: ...\n"
        "def engines() -> 'Any': ...\n"
        "def parts(parts: AttemptParts) -> AttemptParts: ...\n"
    )
    problems = refusals(source, "src/dev_org/entries/commands/wiring.py", frozenset())
    assert len(problems) == 2
    assert problems[0].startswith("src/dev_org/entries/commands/wiring.py::engines takes or returns Any")
    assert problems[1].startswith(
        "src/dev_org/entries/commands/wiring.py::hand_in_engines takes or returns ModuleType"
    )
    assert all("AttemptParts" in problem for problem in problems)
