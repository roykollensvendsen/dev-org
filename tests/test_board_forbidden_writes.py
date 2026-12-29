"""dev-org never deletes or renames on the owner's board (BOARD-R38, issue #5622).

The board page forbids deleting an issue, a comment or a label, and renaming
a label. The scan reads every Python source under ``src/dev_org`` for a GitHub
call that would do one of them, in each form the product can send: a REST
call, a ``gh`` command and a GraphQL mutation. Taking a label off one issue
and deleting a branch stay allowed.

The scan reads what a call spells out. A ``DELETE`` whose path it cannot read
fails too, so moving the path out of sight does not pass.
"""

from __future__ import annotations

import ast
import re
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dev_org"

#: One word of a call, with the line it stands on.
Word = tuple[int, str]

#: A value the source does not spell out.
UNKNOWN = "{}"

#: The GraphQL mutations that delete an issue, a comment or a label, or change a label.
MUTATION = re.compile(r"\b(deleteIssue|deleteIssueComment|deleteLabel|updateLabel)\b")

#: The REST paths of one issue, one comment and one label of the repository.
BOARD_PATH = re.compile(r"(^|/)issues/[^/]+$|(^|/)issues/comments/[^/]+$|(^|/)labels/[^/]+$")

#: The path of one label on one issue: a DELETE takes the label off and leaves the label itself.
LABEL_ON_ISSUE = re.compile(r"(^|/)issues/[^/]+/labels/[^/]+$")

#: The path of one label of the repository, which a PATCH renames.
LABEL_PATH = re.compile(r"(^|/)labels/[^/]+$")

#: The ways a word names the HTTP method: alone, or glued to its ``gh api`` option.
DELETES = ("DELETE", "-XDELETE", "--method=DELETE")
CHANGES = ("PATCH", "-XPATCH", "--method=PATCH")

#: What every forbidden call holds in one form or another; a source without any is not read further.
TRACES = (
    *("DELETE", "PATCH", "--delete-last", "deleteIssue", "deleteLabel", "updateLabel"),
    *('"delete"', "'delete'", '"edit"', "'edit'", "gh issue delete", "gh label "),
)


def _joined(node: ast.JoinedStr, names: dict[str, str]) -> str:
    """An f-string's text, with ``{}`` for each value the source does not spell out."""
    return "".join(_text(part, names) for part in node.values)


def _text(node: ast.AST, names: dict[str, str]) -> str:
    """The text an expression spells out, with ``{}`` where it does not."""
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.JoinedStr():
            return _joined(node, names)
        case ast.FormattedValue(value=value):
            return _text(value, names)
        case ast.Name(id=name):
            return names.get(name, UNKNOWN)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return _text(left, names) + _text(right, names)
        case _:
            return UNKNOWN


def _assigned(tree: ast.AST) -> dict[str, str]:
    """The text of each name the source sets to a string once, so a path kept in a name is read."""
    found: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            found.setdefault(node.targets[0].id, []).append(node.value)
    return {name: _text(values[0], {}) for name, values in found.items() if len(values) == 1}


def _parts(node: ast.AST) -> list[ast.expr]:
    """The arguments of a call, or the items of a list or tuple."""
    match node:
        case ast.Call(args=args, keywords=keywords):
            return [*args, *(keyword.value for keyword in keywords)]
        case ast.List(elts=items) | ast.Tuple(elts=items):
            return items
        case _:
            return []


def _words(node: ast.AST, names: dict[str, str]) -> list[Word]:
    """Each word a call or a list holds, lists inside it included, in order."""
    words: list[Word] = []
    for part in _parts(node):
        if isinstance(part, (ast.List, ast.Tuple)):
            words += _words(part, names)
        else:
            words.append((part.lineno, _text(part, names)))
    return words


def _paths(words: list[Word]) -> list[str]:
    """The words that are a path, without the question behind them."""
    return [word.partition("?")[0] for _line, word in words if "/" in word]


def _hides_or_names_the_board(paths: list[str]) -> bool:
    """Whether a DELETE of these paths reaches the board, or shows no path at all."""
    return not paths or any(BOARD_PATH.search(path) and not LABEL_ON_ISSUE.search(path) for path in paths)


def _renames(paths: list[str]) -> bool:
    """Whether a PATCH of these paths changes a label of the repository."""
    return any(LABEL_PATH.search(path) for path in paths)


def _rest_lines(words: list[Word]) -> set[int]:
    """The lines of the methods that delete on the board or change a label."""
    paths = _paths(words)
    methods = (*(DELETES if _hides_or_names_the_board(paths) else ()), *(CHANGES if _renames(paths) else ()))
    return {line for line, word in words if word in methods}


def _gh_lines(words: list[Word]) -> set[int]:
    """The lines of ``gh`` words that delete an issue, a comment or a label, or rename a label."""
    pairs = list(pairwise(words))
    lines = {line for (_, noun), (line, verb) in pairs if noun in ("issue", "label") and verb == "delete"}
    lines |= {line for line, word in words if word == "--delete-last"}
    if any((noun, verb) == ("label", "edit") for (_, noun), (_, verb) in pairs):
        lines |= {line for line, word in words if word in ("--name", "-n") or word.startswith("--name=")}
    return lines


def _strings(tree: ast.AST) -> Iterator[Word]:
    """Each line of each string of the source, its explanations left out."""
    told = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in told:
            yield from enumerate(node.value.splitlines(), node.lineno)


def _string_lines(tree: ast.AST) -> set[int]:
    """The lines of strings that hold a forbidden mutation or a whole ``gh`` command."""
    texts = list(_strings(tree))
    lines = {line for line, text in texts if MUTATION.search(text)}
    for line, text in texts:
        if text.lstrip().startswith("gh "):
            words = [(line, word) for word in text.split()]
            lines |= _gh_lines(words) | (_rest_lines(words) if " api " in text else set())
    return lines


def forbidden_calls_in(text: str, name: str) -> list[str]:
    """Each line of one source that deletes or renames on the board, as ``name:line``."""
    if not any(trace in text for trace in TRACES):
        return []
    tree = ast.parse(text)
    names = _assigned(tree)
    lines = _string_lines(tree)
    for node in ast.walk(tree):
        words = _words(node, names)
        lines |= _rest_lines(words) | _gh_lines(words)
    return [f"{name}:{line}" for line in sorted(lines)]


def test_no_source_deletes_or_renames_on_the_board() -> None:
    sources = sorted(SRC.rglob("*.py"))
    assert len(sources) > 500

    found = [
        where
        for path in sources
        for where in forbidden_calls_in(path.read_text(encoding="utf-8"), str(path.relative_to(ROOT)))
    ]

    assert found == [], f"a source deletes or renames on the owner's board (BOARD-R38): {found}"


#: One made-up source for each forbidden call, in each form the product can send it.
FORBIDDEN = {
    "an issue by REST": 'self._api("DELETE", f"/repos/{self.repo}/issues/{number}")',
    "an issue by gh": 'run([gh, "issue", "delete", number, "--yes"])',
    "an issue by a gh line": 'COMMAND = "gh issue delete 7 --yes"',
    "an issue by GraphQL": 'QUERY = "mutation { deleteIssue(input: $input) { clientMutationId } }"',
    "a comment by REST": 'self._api("DELETE", f"/repos/{self.repo}/issues/comments/{comment}")',
    "a comment by gh api": 'run(["api", "-X", "DELETE", f"repos/{repo}/issues/comments/{comment}"])',
    "a comment by a gh api line": 'COMMAND = "gh api -X DELETE repos/o/r/issues/comments/7"',
    "a comment by gh": 'self._run("issue", "comment", number, "--delete-last")',
    "a comment by GraphQL": 'QUERY = "mutation { deleteIssueComment(input: $input) { id } }"',
    "a label by REST": 'self._api_list("DELETE", f"/repos/{self.repo}/labels/{label}")',
    "a label by urllib": 'Request(f"https://api.github.com/repos/{repo}/labels/{label}", method="DELETE")',
    "a label by gh": 'self._run("label", "delete", name, "--yes")',
    "a label by GraphQL": 'QUERY = "mutation { deleteLabel(input: $input) { clientMutationId } }"',
    "a label's name by REST": 'self._api("PATCH", f"/repos/{repo}/labels/{old}", body={"new_name": new})',
    "a label's name by gh": 'self._run("label", "edit", old, "--name", new)',
    "a label's name by GraphQL": 'QUERY = "mutation { updateLabel(input: $input) { label { id } } }"',
    "a path kept in a name": 'path = f"/repos/{repo}/issues/{number}"; self._api("DELETE", path)',
    "a path put together": 'self._api("DELETE", "/repos/" + repo + "/labels/" + label)',
    "a path out of sight": 'self._api("DELETE", self.path_of(number))',
}

#: The calls that look alike and stay allowed.
ALLOWED = '''"""Never gh issue delete here, and never deleteLabel."""
self._api_list("DELETE", f"/repos/{self.repo}/issues/{number}/labels/{label}")
self._api("DELETE", f"/repos/{self.repo}/git/refs/heads/{branch}")
self._api("PATCH", f"/repos/{self.repo}/issues/{number}", body={"body": body})
self._run("label", "create", name, "--force")
cur.execute("DELETE FROM devorg_operations WHERE operation_key = %s", (key,))
'''


@pytest.mark.parametrize("call", FORBIDDEN.values(), ids=FORBIDDEN.keys())
def test_each_forbidden_call_is_caught(call: str) -> None:
    name = "src/dev_org/gateway/planted.py"

    assert forbidden_calls_in(f"{ALLOWED}\n{call}\n", name) == [f"{name}:8"]
