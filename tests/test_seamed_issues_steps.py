"""What the loop reads from a folder used as its board (issue #2769)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org.attempts.records import _seamed_issues
from dev_org.gateway.board_dir import BoardDirAdapter

if TYPE_CHECKING:
    from pathlib import Path


class _PullRequests:
    """The open pull requests, by branch."""

    def __init__(self, *branches: str) -> None:
        self.branches = branches

    def find_pr(self, *, branch: str) -> str | None:
        return "https://example.test/pr/1" if branch in self.branches else None


class _RawBoard(BoardDirAdapter):
    """A board that hands over its issues exactly as given."""

    def __init__(self, *raws: dict[str, object]) -> None:
        super().__init__("unused")
        self.raws = list(raws)

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.raws


def _folder(root: Path, *issues: dict[str, object]) -> BoardDirAdapter:
    """A real board folder holding these issues."""
    (root / "issues").mkdir(parents=True)
    for issue in issues:
        path = root / "issues" / f"{issue['number']}.json"
        path.write_text(json.dumps(issue), encoding="utf-8")
    return BoardDirAdapter(root)


def test_closed_issues_are_left_out(tmp_path: Path) -> None:
    """Only open issues come back, and an issue without a state is open."""
    board = _folder(
        tmp_path,
        {"number": 1, "title": "Open", "state": "OPEN"},
        {"number": 2, "title": "Closed", "state": "CLOSED"},
        {"number": 3, "title": "Small letters", "state": "open"},
        {"number": 4, "title": "Closed in small letters", "state": "closed"},
        {"number": 5, "title": "No state"},
    )

    issues = _seamed_issues(board, _PullRequests(), None)

    assert [(issue.external_id, issue.title) for issue in issues] == [
        ("1", "Open"),
        ("3", "Small letters"),
        ("5", "No state"),
    ]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({}, frozenset()),
        ({"labels": None}, frozenset()),
        ({"labels": "ready"}, frozenset()),
        ({"labels": {"name": "ready"}}, frozenset()),
        ({"labels": []}, frozenset()),
        ({"labels": ["ready", "bug", "ready"]}, frozenset({"ready", "bug"})),
    ],
)
def test_missing_or_malformed_labels_read_as_none(
    fields: dict[str, object], expected: frozenset[str]
) -> None:
    """Labels count only when the board gives them as a list."""
    board = _RawBoard({"external_id": "7", **fields})

    (issue,) = _seamed_issues(board, _PullRequests(), None)

    assert issue.labels == expected
    assert (issue.title, issue.body) == ("", "")


def test_a_dependency_is_open_only_while_the_folder_holds_it_open(tmp_path: Path) -> None:
    """A closed dependency, or one the folder does not hold, counts as done."""
    body = "## Depends on\n\n- #2\n- #3\n- #99\n"
    board = _folder(
        tmp_path,
        {"number": 1, "title": "Waiting", "body": body},
        {"number": 2, "title": "Still open", "state": "OPEN"},
        {"number": 3, "title": "Done", "state": "CLOSED"},
    )

    issues = {issue.external_id: issue for issue in _seamed_issues(board, _PullRequests(), None)}

    assert issues["1"].body == body
    assert issues["1"].dependencies == {"2": "open", "3": "completed", "99": "completed"}
    assert issues["2"].dependencies == {}
