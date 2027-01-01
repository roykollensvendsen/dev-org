"""Every ``dev-org`` command a view or an error suggests is one dev-org accepts (CLI-R44).

A view ends with commands to type, and an error's ``next:`` line names one.
The source is read, not run, so a suggestion on a path no other test reaches
is held to the rule too. Each command goes through the real argument parser,
which reads it and never carries it out.
"""

from __future__ import annotations

import ast
import re
import shlex
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.cli import build_parser
from dev_org.service.loop.cli_errors import CliError

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable, Iterator

ROOT = Path(__file__).parent.parent
SOURCE = ROOT / "src" / "dev_org"

#: The source of ``status``, ``next``, ``needs``, ``show`` and the views they share.
VIEWS = (
    "entries/cli/cli_view.py",
    "entries/commands/needs.py",
    "entries/commands/next.py",
    "entries/commands/show/*.py",
    "entries/commands/status/*.py",
    "core/observe/views/views/*.py",
)

#: The fields whose text becomes an error's ``next:`` line, or a command a view shows.
#: ``fix`` and ``command`` are a hub check's, which a refused delivery joins into its ``next:``.
FIELDS = frozenset({"next_step", "next", "fix", "command", "asks", "read_first", "answer_with", "resumes"})

#: What stands in for a placeholder, and for a command word the program fills in itself.
FILLED = "13"
A_COMMAND = "show"

#: The words that carry a sentence on, as in "run dev-org audit again" or "dev-org makes its own".
#: A new one is added here by hand, so a misspelled argument is never taken for prose.
PROSE = frozenset({"again", "against", "from", "in", "its", "makes", "or", "reads", "to"})

_ENDS = re.compile(r"[\n`;]|, | && | \|\| ")
_PLACEHOLDER = re.compile(r"<[^<>]+>")
#: The parser's own words when a filled-in placeholder stands where only some words fit.
_ONE_OF = re.compile(rf"invalid choice: '{FILLED}' \(choose from '?([\w-]+)")


@dataclass(frozen=True)
class Suggestion:
    """One suggested command, with its placeholders filled in, and where it is written."""

    file: Path
    line: int
    command: str


def _text(node: ast.AST) -> str | None:
    """The text an expression spells, each value put into it filled in; None when it is no text."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(_text(part) or FILLED for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left), _text(node.right)
        return None if left is None and right is None else (left or FILLED) + (right or FILLED)
    return None


def _is_no_suggestion(node: ast.AST) -> bool:
    """A docstring, or a pattern the program searches with: neither is shown to the operator."""
    if isinstance(node, ast.Expr):
        return isinstance(node.value, ast.Constant)
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "compile"


def _texts(node: ast.AST) -> Iterator[tuple[int, str]]:
    """Every whole text at or below a node, with its line."""
    if _is_no_suggestion(node):
        return
    text = _text(node)
    if text is not None:
        yield getattr(node, "lineno", 0), text
        return
    for child in ast.iter_child_nodes(node):
        yield from _texts(child)


def _named_values(tree: ast.Module) -> dict[str, list[ast.expr]]:
    """Every value the module gives each plain name, so ``next_step=NEXT`` can be followed."""
    values: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for name in (part for target in node.targets for part in ast.walk(target)):
                if isinstance(name, ast.Name):
                    values.setdefault(name.id, []).append(node.value)
    return values


def _fields(node: ast.AST) -> Iterator[ast.expr]:
    """The values a node gives to one of FIELDS, by keyword or as a dictionary's key."""
    if isinstance(node, ast.keyword) and node.arg in FIELDS:
        yield node.value
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and key.value in FIELDS:
                yield value


def _next_texts(tree: ast.Module) -> Iterator[tuple[int, str]]:
    """Every text the module hands to an error's next step, or prints as a ``next:`` line."""
    named = _named_values(tree)
    for node in ast.walk(tree):
        for value in _fields(node):
            for source in named.get(value.id, []) if isinstance(value, ast.Name) else [value]:
                yield from _texts(source)
    yield from ((line, text) for line, text in _texts(tree) if "next: " in text)


def _command(words: str) -> str | None:
    """The command that starts these words, or None when ``dev-org`` is only named in a sentence."""
    typed = shlex.split(_PLACEHOLDER.sub(FILLED, words).rstrip(" .:)"))
    end = next((at for at, word in enumerate(typed) if word in PROSE), len(typed))
    if end == 0:
        return None
    first = A_COMMAND if typed[0] == FILLED else typed[0]
    return shlex.join(["dev-org", first, *typed[1:end]])


def _suggestions(file: Path, texts: Iterable[tuple[int, str]]) -> Iterator[Suggestion]:
    """Every command written in the texts of one file."""
    for line, text in texts:
        for part in _ENDS.split(text):
            for words in re.split(r"\bdev-org ", part)[1:]:
                command = _command(words)
                if command is not None:
                    yield Suggestion(file, line, command)


def _modules(files: Iterable[Path]) -> Iterator[tuple[Path, ast.Module]]:
    """Each file that names ``dev-org`` with a word after it, read as code."""
    for file in sorted(set(files)):
        source = file.read_text()
        if "dev-org " in source:
            yield file, ast.parse(source)


def _in_views(root: Path) -> list[Suggestion]:
    """Every command the views under ``root`` suggest."""
    files = (file for pattern in VIEWS for file in root.glob(pattern))
    return [found for file, tree in _modules(files) for found in _suggestions(file, _texts(tree))]


def _in_next_lines(root: Path) -> list[Suggestion]:
    """Every command the ``next:`` lines of the code under ``root`` suggest."""
    files = (file for file in root.rglob("*.py") if "tests" not in file.relative_to(root).parts)
    return [found for file, tree in _modules(files) for found in _suggestions(file, _next_texts(tree))]


@cache
def _parser() -> argparse.ArgumentParser:
    """The parser ``dev-org`` itself uses, built once: it takes a moment to build."""
    return build_parser()


@cache
def _refusal(command: str) -> str | None:
    """Why the real parser refuses a command, or None when it accepts it.

    ``--help`` is taken off first: argparse answers it before it looks at the
    rest of the line, and so would hide an option that does not exist. A
    placeholder that takes only certain words is filled with the first of them.
    """
    typed = [word for word in shlex.split(command)[1:] if word != "--help"]
    try:
        _parser().parse_args(typed)
    except CliError as error:
        fits = _ONE_OF.search(str(error))
        if fits is None:
            return str(error)
        return _refusal(command.replace(f" {FILLED}", f" {fits[1]}", 1))
    return None


def _refused(suggestions: Iterable[Suggestion], root: Path) -> list[str]:
    """One line for each suggestion the parser refuses: the file, the line, the command and why."""
    reasons = {found: _refusal(found.command) for found in suggestions}
    return [
        f"{found.file.relative_to(root)}:{found.line}: `{found.command}`: {reason}"
        for found, reason in reasons.items()
        if reason is not None
    ]


def _commands(suggestions: Iterable[Suggestion], file: str) -> set[str]:
    """The commands found in one source file."""
    return {found.command for found in suggestions if found.file == SOURCE / file}


def test_every_command_a_view_suggests_is_accepted_by_the_parser() -> None:
    """CLI-R44: what ``status``, ``next``, ``needs``, ``show`` and the shared views tell you to type."""
    suggestions = _in_views(SOURCE)
    # The reading is not blind: it finds commands known to stand in the views.
    assert {"dev-org transcript 13", "dev-org answer 13 13"} <= _commands(
        suggestions, "core/observe/views/views/needs.py"
    )
    assert "dev-org approve 13" in _commands(suggestions, "entries/commands/status/render.py")
    assert _refused(suggestions, ROOT) == []


def test_every_command_an_error_names_as_the_next_step_is_accepted_by_the_parser() -> None:
    """CLI-R44: the ``next:`` line of an error, written in place, kept under a name or printed."""
    suggestions = _in_next_lines(SOURCE)
    assert "dev-org show 13" in _commands(suggestions, "entries/commands/approve.py")
    assert "dev-org import FILE" in _commands(suggestions, "service/board/work_import_wiring.py")
    assert "dev-org deliver 13" in _commands(suggestions, "entries/commands/stop/stop_issue.py")
    assert _refused(suggestions, ROOT) == []


_MADE_UP = """\"\"\"dev-org nonsense in a docstring is not shown to anyone.\"\"\"

NEXT = "run dev-org doctor --bogus again"


def lines(number):
    return [f"dev-org show {number}", f"dev-org aprove {number}"]


def refuse(number):
    raise usage("no", next_step=NEXT)
"""


def test_a_made_up_suggestion_is_refused_with_its_file_line_and_command(tmp_path: Path) -> None:
    """An unknown command in a view, and an unknown option in a ``next:`` line, are each named."""
    view = tmp_path / "entries" / "commands" / "needs.py"
    view.parent.mkdir(parents=True)
    view.write_text(_MADE_UP)
    option = "entries/commands/needs.py:3: `dev-org doctor --bogus`: unrecognized arguments: --bogus"
    command = 'entries/commands/needs.py:7: `dev-org aprove 13`: there is no command "aprove"'
    assert _refused(_in_views(tmp_path), tmp_path) == [option, command]
    assert _refused(_in_next_lines(tmp_path), tmp_path) == [option]
