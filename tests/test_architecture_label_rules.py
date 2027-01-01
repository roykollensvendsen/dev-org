"""Label names and hold rules are taken from their own modules, never the selector.

``dev_org.model.board.board`` once re-exported three label names of
``dev_org.model.names.labels`` and the hold rules of ``dev_org.model.board.board_holds``,
so modules reached all of the selector for one string (issue #4864). This
test fails when a module under ``src/`` takes one of those names from
``dev_org.model.board.board`` again, by ``from dev_org.model.board.board import ...`` or
as an attribute of the module. It reuses the reader of the file-rule guard.
"""

from __future__ import annotations

import ast

from tests.test_architecture_file_rules import SRC, _board_aliases

from dev_org.model.board import board

LABEL_AND_HOLD_RULES = frozenset(
    {
        "READY_LABEL",
        "NEEDS_SPLIT_LABEL",
        "NEEDS_HUMAN_LABEL",
        "closed_by_body",
        "in_inbox",
        "pr_claims",
        "issues_held_by_open_prs",
        "issues_held_by_ready_prs",
    }
)


def _names_of(node: ast.AST, aliases: set[str]) -> set[str]:
    """The names one node takes from ``dev_org.model.board.board``, if any."""
    if isinstance(node, ast.ImportFrom) and node.module == "dev_org.model.board.board":
        return {alias.name for alias in node.names}
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
        return {node.attr}
    return set()


def _taken_names(tree: ast.Module) -> set[str]:
    """The label and hold names ``tree`` takes from ``dev_org.model.board.board``."""
    aliases = _board_aliases(tree)
    taken: set[str] = set()
    for node in ast.walk(tree):
        taken |= _names_of(node, aliases)
    return taken & LABEL_AND_HOLD_RULES


def test_no_module_takes_a_label_or_hold_rule_from_the_selector() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        names = _taken_names(ast.parse(path.read_text(encoding="utf-8")))
        offenders.extend(f"{path.relative_to(SRC)}: {name}" for name in sorted(names))
    assert not offenders, "take these from dev_org.model.names.labels or board_holds:\n" + "\n".join(
        offenders
    )


def test_the_board_no_longer_offers_the_names_it_passed_on() -> None:
    assert LABEL_AND_HOLD_RULES.isdisjoint(board.__all__)


def _imported_from_owners(tree: ast.Module) -> set[str]:
    """The names ``tree`` imports from the label and hold modules."""
    owners = {"dev_org.model.names.labels", "dev_org.model.board.board_holds"}
    found: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module in owners:
            found |= {alias.asname or alias.name for alias in node.names}
    return found


def _used_names(tree: ast.Module) -> set[str]:
    """Every bare name ``tree`` reads somewhere in its code."""
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def test_the_board_imports_only_the_label_and_hold_names_it_uses() -> None:
    tree = ast.parse((SRC / "dev_org" / "model" / "board" / "board.py").read_text(encoding="utf-8"))
    unused = _imported_from_owners(tree) - _used_names(tree)
    assert not unused, f"model/board/board.py passes these on without using them: {sorted(unused)}"


def test_the_label_check_sees_both_ways_of_taking_a_name() -> None:
    source = "from dev_org.model.board.board import READY_LABEL\nfrom dev_org.model.board import board as b\nb.pr_claims([])\n"
    assert _taken_names(ast.parse(source)) == {"READY_LABEL", "pr_claims"}
