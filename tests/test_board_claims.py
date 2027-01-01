"""The pull request hold rules, tested in their own module (issue #3071).

An open pull request holds the issues it will close, so dev-org never delivers
the same issue twice. Those rules stand in ``dev_org.model.board.board_holds``; these
tests call that module directly, and check that it never reaches back into the
board it was moved out of.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.model.board.board_holds import issues_held_by_open_prs, pr_claims
from dev_org.model.names.labels import PARTIAL_LABEL

MODULE = (
    pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org" / "model" / "board" / "board_holds.py"
)


def _branch_issue(branch: str) -> str:
    """A stand-in branch reader: ``issue-N`` names issue N, anything else none."""
    return branch.removeprefix("issue-") if branch.startswith("issue-") else ""


def test_a_draft_kept_for_a_retry_does_not_hold_its_own_issue() -> None:
    retry = {"headRefName": "issue-42", "isDraft": True, "labels": [{"name": PARTIAL_LABEL}], "body": ""}
    assert issues_held_by_open_prs([retry], branch_issue=_branch_issue) == frozenset()
    assert pr_claims([retry], branch_issue=_branch_issue) == (frozenset(), frozenset())


def test_a_draft_without_the_retry_label_still_holds_its_issue() -> None:
    draft = {"headRefName": "issue-42", "isDraft": True, "labels": [], "body": ""}
    assert issues_held_by_open_prs([draft], branch_issue=_branch_issue) == frozenset({"42"})


def _imported_modules(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def test_the_hold_rules_never_import_the_board() -> None:
    imported = _imported_modules(MODULE.read_text(encoding="utf-8"))
    assert "dev_org.model.board.board" not in imported
