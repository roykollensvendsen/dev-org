"""A pure move proves itself with unchanged passing tests (t-GH-1086)."""

from __future__ import annotations

from dev_org.core.delivery.checks.refactor_evidence import only_moves


def test_a_branch_of_refactor_and_test_commits_only_moves() -> None:
    subjects = "refactor: Give the journal its own folder\ntest: Point the tests at the new folder\n"
    assert only_moves(subjects)


def test_a_branch_with_a_feature_or_fix_does_not_only_move() -> None:
    assert not only_moves("refactor: Move the reader\nfeat: Add a new reader\n")
    assert not only_moves("fix: Mend the reader\n")


def test_an_empty_branch_does_not_only_move() -> None:
    assert not only_moves("")
