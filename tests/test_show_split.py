"""The show command stays split into gathering and writing (issue #1910).

``dev-org show`` reads its facts in one module and writes them in another,
shaped like status and health. These tests keep it that way: the gathering
side never prints, the command's own module only picks a form and prints,
and no file of the split grows past the 800-line limit.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org" / "entries" / "commands"
GATHER = ROOT / "status" / "show_gather.py"
RENDER = ROOT / "status" / "show_render.py"
ENTRY = ROOT / "show" / "__init__.py"
LIMIT = 800


def _tree(path: pathlib.Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _called_names(tree: ast.Module) -> set[str]:
    calls = [node.func for node in ast.walk(tree) if isinstance(node, ast.Call)]
    return {ast.unparse(func) for func in calls}


def _imported(tree: ast.Module) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return found


def test_the_gathering_side_of_show_never_prints() -> None:
    """What ``show`` gathers is plain data: no print and no printing helper."""
    tree = _tree(GATHER)
    assert "print" not in _called_names(tree)
    assert "dev_org.entries.cli.cli_shell" not in _imported(tree)


def test_the_writing_side_of_show_returns_text_and_the_json_view() -> None:
    """The renderer gives back lines and the JSON view; it prints nothing itself."""
    tree = _tree(RENDER)
    defined = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {"render", "as_view", "human_view"} <= defined
    assert "print" not in _called_names(tree)


def test_the_show_command_only_joins_gathering_and_writing() -> None:
    """The command's own module reads nothing itself: it calls the two sides."""
    called = _called_names(_tree(ENTRY))
    assert {"show_gather.gather", "show_render.render", "show_render.as_view"} <= called


def test_no_file_of_the_show_split_is_over_the_line_limit() -> None:
    """Each of the three files stays at or under the 800-line limit."""
    files = (GATHER, RENDER, ENTRY)
    lengths = {path.name: len(path.read_text(encoding="utf-8").splitlines()) for path in files}
    assert max(lengths.values()) <= LIMIT, lengths
