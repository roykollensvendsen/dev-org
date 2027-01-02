"""A pushed dev-org branch with no pull request holds the files it changed (issue #6869).

BOARD-R16 and DEL-R15 hold a ready issue while another issue's branch holds one
of its files. These tests read a fake GitHub through the real board read and
let the real loop pick from it.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board_files import IN_FLIGHT

if TYPE_CHECKING:
    import pytest

    from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]

SHARED = "src/dev_org/shared.py"
HOLDER_BRANCH = "devorg/6201-holder-work"


def _body(*paths: str) -> str:
    files = "\n".join(f"- {path}" for path in paths)
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n{files}\n\n## Depends on\n\n- nothing\n"
    )


def _issue(number: int, *paths: str, ready: bool = True) -> dict[str, object]:
    names = ("type:delivery", "prio:2", "ready") if ready else ("type:delivery", "prio:2")
    labels = [{"name": name} for name in names]
    return {
        "number": number,
        "title": f"Issue {number}",
        "labels": labels,
        "body": _body(*paths),
        "author": {},
    }


class _GitHub:
    """A fake ``gh``: the open issues, open pull requests, branches and what each branch changed."""

    def __init__(self, branches: dict[str, list[str]], prs: list[dict[str, object]] | None = None) -> None:
        #: Issue #6201 is open but in work, so only its branch matters; issue #6202 waits to be picked.
        self.issues = [_issue(6201, "src/dev_org/other.py", ready=False), _issue(6202, SHARED)]
        self.branches = branches
        self.prs = prs or []

    def __call__(self, cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, json.dumps(self._answer(cmd)), "")

    def _answer(self, cmd: list[str]) -> object:
        if cmd[1:3] == ["issue", "list"]:
            return self.issues
        if cmd[1:3] == ["pr", "list"]:
            return self.prs
        path = cmd[-1] if cmd[1] == "api" else ""
        if "/git/matching-refs/heads/devorg/" in path:
            return [{"ref": f"refs/heads/{name}"} for name in self.branches if name.startswith("devorg/")]
        if "/compare/main..." in path:
            return {"files": [{"filename": name} for name in self.branches.get(path.split("...")[-1], [])]}
        return []


def _read(github: _GitHub, monkeypatch: pytest.MonkeyPatch) -> list[BoardIssue]:
    monkeypatch.setattr(reads, "gh", lambda: "gh")
    monkeypatch.setattr(reads, "expert_lines", lambda *_a, **_k: {})
    monkeypatch.setattr(reads, "trust_facts", lambda _gh, _repo, board, **_k: board)
    monkeypatch.setattr(reads, "keep_inbox", lambda *_a: None)
    monkeypatch.setattr(reads, "hold_edited", lambda _repo, board, _raw: board)
    monkeypatch.setattr(reads, "_keep_closed", lambda *_a, **_k: None)
    return reads._fetch_github_issues("owner/repo", run=github)  # noqa: SLF001 - the live read, no copy


def _look(board: list[BoardIssue]) -> tuple[BoardIssue | None, Events]:
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    return loop.run_once(), events


def _skip_reason(events: Events, number: str) -> str:
    reasons = [
        str(p["reason"]) for kind, p in events if kind == "loop.skipped" and p["external_id"] == number
    ]
    return reasons[-1] if reasons else ""


def _picked(github: _GitHub, monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], Events]:
    """The issue one look picks from the board read, if any, and that look's events."""
    board = _read(github, monkeypatch)
    chosen, events = _look(board)
    picked = [] if chosen is None else [chosen.external_id]
    return picked, events


def test_a_pushed_devorg_branch_without_pr_holds_the_files_it_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1: issue #6202 shares a file with issue #6201's pushed branch, so it waits and the reason says why."""
    github = _GitHub({HOLDER_BRANCH: [SHARED, "src/dev_org/other.py"]})

    picked, events = _picked(github, monkeypatch)

    assert picked == []
    reason = _skip_reason(events, "6202")
    assert reason.startswith(IN_FLIGHT)
    assert SHARED in reason
    assert HOLDER_BRANCH in reason


def test_the_branch_s_own_issue_is_not_held_by_its_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    """A delivered issue whose branch has no pull request may still be picked again."""
    github = _GitHub({HOLDER_BRANCH: ["src/dev_org/other.py"]})
    github.issues = [_issue(6201, "src/dev_org/other.py")]

    picked, _events = _picked(github, monkeypatch)

    assert picked == ["6201"]


def test_a_deleted_branch_frees_the_held_issue_at_the_next_look(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: once the branch is gone, issue #6202 is picked at the next look."""
    github = _GitHub({HOLDER_BRANCH: [SHARED]})
    assert _picked(github, monkeypatch)[0] == []

    github.branches = {}

    assert _picked(github, monkeypatch)[0] == ["6202"]


def test_a_branch_whose_pull_request_is_open_holds_by_the_pull_request_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC2: once a pull request comes from the branch, the branch itself no longer holds anything."""
    pr = {
        "number": 7000,
        "headRefName": HOLDER_BRANCH,
        "body": "",
        "isDraft": False,
        "labels": [],
        "files": [],
    }
    github = _GitHub({HOLDER_BRANCH: [SHARED]}, prs=[pr])

    board = _read(github, monkeypatch)

    assert all(not issue.branch_files for issue in board)


def test_a_branch_of_a_closed_issue_holds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: after a merge closes issue #6201, its leftover branch no longer holds issue #6202."""
    github = _GitHub({HOLDER_BRANCH: [SHARED]})
    assert _picked(github, monkeypatch)[0] == []

    github.issues = [_issue(6202, SHARED)]

    assert _picked(github, monkeypatch)[0] == ["6202"]


def test_a_person_s_branch_never_blocks_a_pick(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: a branch whose name does not start with ``devorg/`` holds no files."""
    github = _GitHub({"roy/6201-holder-work": [SHARED], "devorg-t-GH-6201-fix": [SHARED]})

    board = _read(github, monkeypatch)

    assert all(not issue.branch_files for issue in board)
    assert _picked(github, monkeypatch)[0] == ["6202"]
