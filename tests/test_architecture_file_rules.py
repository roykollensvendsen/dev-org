"""The file rules are taken from their own module, never through the selector.

``dev_org.core.board`` once re-exported the file rules of
``dev_org.core.board_files``, so nine modules reached all of the selector for
a few small functions (issue #4863). This test fails when a module under
``src/`` takes one of those names from ``dev_org.core.board`` again, either
by ``from dev_org.core.board import ...`` or as an attribute of the module.
"""

from __future__ import annotations

import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"

FILE_RULES = frozenset(
    {
        "EXPECTED_FILES_MARKER",
        "declared_files",
        "expected_files",
        "files_overlap",
        "has_expected_files",
        "lane_files",
        "overlap_partners",
    }
)


def _board_aliases(tree: ast.Module) -> set[str]:
    """The local names that stand for the module ``dev_org.core.board``."""
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "dev_org.core":
            aliases.update(alias.asname or alias.name for alias in node.names if alias.name == "board")
    return aliases


def _taken_names(tree: ast.Module) -> set[str]:
    """The file-rule names ``tree`` takes from ``dev_org.core.board``."""
    taken: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "dev_org.core.board":
            taken.update(alias.name for alias in node.names)
    aliases = _board_aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            taken.add(node.attr)
    return taken & FILE_RULES


def test_no_module_takes_the_file_rules_from_the_selector() -> None:
    offenders = []
    for path in sorted(SRC.rglob("*.py")):
        names = _taken_names(ast.parse(path.read_text(encoding="utf-8")))
        offenders.extend(f"{path.relative_to(SRC)}: {name}" for name in sorted(names))
    assert not offenders, "take these from dev_org.core.board_files instead:\n" + "\n".join(offenders)


def test_the_check_sees_both_ways_of_taking_a_rule() -> None:
    source = (
        "from dev_org.core.board import lane_files\n"
        "from dev_org.core import board as b\n"
        "b.expected_files('')\n"
    )
    assert _taken_names(ast.parse(source)) == {"lane_files", "expected_files"}
