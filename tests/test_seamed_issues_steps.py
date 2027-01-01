"""What the loop reads from a folder used as its board (issue #2769)."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.adapters.gateway.board_dir import BoardDirAdapter
from dev_org.service.delivery.attempts import records
from dev_org.service.delivery.attempts.records import _seamed_issues

_LIMIT = 10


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


@pytest.fixture
def working_copy(tmp_path: Path) -> Path:
    """A repository holding a delivery branch for issue 1 and nothing for issue 11."""
    copy = tmp_path / "copy"
    author = ["-c", "user.name=Test", "-c", "user.email=test@example.test"]
    subprocess.run(["git", "init", "-q", str(copy)], check=True)
    subprocess.run(
        ["git", "-C", str(copy), *author, "commit", "-q", "--allow-empty", "-m", "Start"], check=True
    )
    subprocess.run(["git", "-C", str(copy), "branch", "devorg/1-an-older-title"], check=True)
    return copy


@pytest.mark.parametrize(
    ("with_copy", "expected"),
    [
        (True, {"1": (True, False), "11": (False, True), "12": (False, True), "13": (False, False)}),
        (False, {"1": (False, False), "11": (False, True), "12": (False, True), "13": (False, False)}),
    ],
)
def test_a_delivery_branch_or_open_pull_request_marks_the_issue(
    tmp_path: Path, working_copy: Path, *, with_copy: bool, expected: dict[str, tuple[bool, bool]]
) -> None:
    """The branch mark needs a working copy; the pull request mark does not."""
    board = _folder(
        tmp_path / "board",
        {"number": 1, "title": "Branch only"},
        {"number": 11, "title": "Add a pager"},
        {"number": 12, "title": "A long title", "body": "Short name: the pager\n"},
        {"number": 13, "title": "Untouched"},
    )
    pulls = _PullRequests("devorg/11-add-a-pager", "devorg/12-the-pager")

    issues = _seamed_issues(board, pulls, working_copy if with_copy else None)

    assert {issue.external_id: (issue.has_branch, issue.has_open_pr) for issue in issues} == expected


def test_reading_the_folder_board_stays_within_complexity_ten() -> None:
    """The reader and every step split out of it are measured as the quality report does."""
    tree = ast.parse(Path(records.__file__).read_text(encoding="utf-8"))
    counts = {node.name: complexity(node) for node in tree.body if isinstance(node, ast.FunctionDef)}

    assert {"_seamed_issues", "_seamed_issue", "_is_open", "_label_set", "_dependency_states"} <= set(counts)
    assert {name: count for name, count in counts.items() if count > _LIMIT} == {}
