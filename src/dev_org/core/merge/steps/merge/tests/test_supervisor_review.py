"""Code reviews go to the supervisor, not the owner (issue #4662).

A pull request that is high risk only through a migration that adds is
labelled ``review:supervisor``; one that drops keeps ``needs:human``. A
change to CI's workflow files that only touches comments is not held. Each
case runs through the loop's own snapshot builder, as the merge pass does.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.merge.steps.merge import pull_request_from_mapping
from dev_org.core.merge.steps.merge.review_ask import ask_for_review, lift_if_reviewed
from dev_org.foundation.state import forms
from dev_org.service.loop.loop_wiring.merge_pass import loop_merge_snapshots

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

MIGRATIONS = "src/dev_org/foundation/state/pg/pg_migrations.py"
WORKFLOW = ".github/workflows/checks.yml"

BEFORE = 'MIGRATIONS = [\n    Migration(2, "baseline", "CREATE TABLE a (id INT)"),\n]\n'
ADDING = BEFORE.replace("]\n", '    Migration(3, "index", "CREATE INDEX a_id ON a (id)"),\n]\n')
DROPPING = BEFORE.replace("]\n", '    Migration(3, "tidy", "ALTER TABLE a DROP COLUMN id"),\n]\n')

STEPS = "jobs:\n  test:\n    # run the tests\n    runs-on: ubuntu-latest\n"


class _Board:
    """GitHub as the loop reads it: one open pull request changing one file."""

    repo = "owner/dev-org"

    def __init__(self, path: str, before: str, after: str) -> None:
        self.path, self.texts = path, (before, after)
        self.calls: list[tuple[str, str]] = []

    def branch_protection(self) -> dict[str, object]:
        return {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": 7, "labels": [], "head_sha": "head"}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return [self.path]

    def pr_file_texts(self, *, pr: str, paths: Sequence[str]) -> dict[str, tuple[str, str]]:
        del pr
        return dict.fromkeys(paths, self.texts)

    def add_issue_label(self, number: str, label: str) -> None:
        del number
        self.calls.append(("label", label))

    def remove_issue_label(self, number: str, label: str) -> None:
        del number
        self.calls.append(("unlabel", label))

    def add_issue_comment(self, number: str, text: str) -> None:
        del number
        self.calls.append(("comment", text))

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.calls.append(("disarm", pr))


@pytest.fixture(autouse=True)
def _own_hold_memory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The CI hold remembers its commits in the test's own folder."""
    monkeypatch.setattr(forms, "ci_hold_path", lambda: tmp_path / "ci-hold.json")


def _asked_label(board: _Board) -> tuple[dict[str, object], list[str]]:
    """The loop's snapshot of the pull request, and the labels asking for its review put on."""
    (snapshot,) = loop_merge_snapshots(board)  # type: ignore[arg-type]
    pr = pull_request_from_mapping(snapshot)
    ask_for_review({}, board, pr, "risk class high needs one review", lambda *_: None)
    return snapshot, [label for kind, label in board.calls if kind == "label"]


def test_a_migration_that_only_adds_is_labelled_for_the_supervisor() -> None:
    """A new index is high risk, but its review is the supervisor's, not the owner's."""
    snapshot, labels = _asked_label(_Board(MIGRATIONS, BEFORE, ADDING))
    assert snapshot["risk"] == "high"
    assert snapshot["review_by"] == "supervisor"
    assert labels == ["review:supervisor"]


def test_a_migration_that_drops_keeps_the_owner_label() -> None:
    """A dropped column rewrites data, so the owner is still asked."""
    snapshot, labels = _asked_label(_Board(MIGRATIONS, BEFORE, DROPPING))
    assert snapshot["risk"] == "high"
    assert "review_by" not in snapshot
    assert labels == ["needs:human"]


def test_the_supervisor_label_comes_off_once_reviewed() -> None:
    """Once the review is there, the label this step put on is taken off again."""
    board = _Board(MIGRATIONS, BEFORE, ADDING)
    (snapshot,) = loop_merge_snapshots(board)  # type: ignore[arg-type]
    pr, asked = pull_request_from_mapping(snapshot), dict[str, str]()
    ask_for_review(asked, board, pr, "risk class high needs one review", lambda *_: None)
    lift_if_reviewed(asked, board, pr, lambda _: True, lambda *_: None)
    assert ("unlabel", "review:supervisor") in board.calls
    assert not asked


def test_a_workflow_change_of_only_comments_is_not_held() -> None:
    """A changed comment in CI's workflow file is neither high risk nor held for the owner."""
    board = _Board(WORKFLOW, STEPS, STEPS.replace("# run the tests", "# run every test"))
    (snapshot,) = loop_merge_snapshots(board)  # type: ignore[arg-type]
    assert snapshot["risk"] == "low"
    assert not snapshot.get("ci_hold")
    assert not snapshot.get("needs_human")
    assert board.calls == []


@pytest.mark.parametrize(
    ("board", "label"),
    [
        (_Board(MIGRATIONS, BEFORE, ADDING), "review:supervisor"),
        (_Board(MIGRATIONS, BEFORE, DROPPING), "needs:human"),
        (_Board(WORKFLOW, STEPS, STEPS.replace("# run the tests", "# run every test")), None),
    ],
    ids=["adding migration", "dropping migration", "comment-only workflow"],
)
def test_the_three_cases_get_their_reviewer(board: _Board, label: str | None) -> None:
    """Each of the three cases ends with its own label, or none, through the loop's own snapshot."""
    (snapshot,) = loop_merge_snapshots(board)  # type: ignore[arg-type]
    if snapshot["risk"] == "high":
        ask_for_review({}, board, pull_request_from_mapping(snapshot), "risk class high", lambda *_: None)
    labels = [name for kind, name in board.calls if kind == "label"]
    assert labels == ([label] if label else [])


def test_a_workflow_change_of_a_step_is_still_held() -> None:
    """A changed line that runs is held for the owner, as before."""
    board = _Board(WORKFLOW, STEPS, STEPS.replace("ubuntu-latest", "ubuntu-24.04"))
    (snapshot,) = loop_merge_snapshots(board)  # type: ignore[arg-type]
    assert snapshot["risk"] == "high"
    assert snapshot["ci_hold"] is True
    assert ("label", "needs:human") in board.calls
