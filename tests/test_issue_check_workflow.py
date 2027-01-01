"""The issue check runs the moment an issue is opened, edited or labelled (BOARD-R43).

BOARD-R43 asks that a new or edited issue is judged by the grammar parser of
BOARD-R4 at once, with each fault told in one comment of the form BOARD-R24
gives. The workflow ``.github/workflows/issue-check.yml`` does this. These
tests read that workflow's triggers, then run its check step against a fake
GitHub, so a change to either fails here instead of going unnoticed.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

    import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "issue-check.yml"

#: Events that fire when a comment is written or edited. The check writes and
#: edits its own comment, so listening to any of these could set it off again.
COMMENT_EVENTS = {"issue_comment", "pull_request_review_comment", "discussion_comment"}

#: The hidden line that marks the check's own comment.
MARKER = "<!-- issue-check -->"


def _on_block(text: str) -> list[str]:
    """The lines of the workflow's top-level ``on:`` block, without the key."""
    lines = text.splitlines()
    start = lines.index("on:") + 1
    block: list[str] = []
    for line in lines[start:]:
        if line and not line.startswith((" ", "#")):
            break
        block.append(line)
    return block


def _events(block: list[str]) -> dict[str, list[str]]:
    """Each event the block listens to, with the activity types it names."""
    events: dict[str, list[str]] = {}
    current = ""
    for line in block:
        key = re.fullmatch(r"  (\w+):.*", line)
        if key:
            current = key.group(1)
            events[current] = []
        types = re.fullmatch(r"\s+types:\s*\[(.*)\]\s*", line)
        if types and current:
            events[current] = [name.strip() for name in types.group(1).split(",")]
    return events


def _check_step_script(text: str) -> Path:
    """The script the workflow's check step runs, as a path in this checkout."""
    found = re.search(r"uv run python (scripts/\S+\.py)", text)
    assert found, "the issue check workflow runs no script"
    return ROOT / found.group(1)


def _load_check_step() -> ModuleType:
    """Import the very script the workflow's check step runs."""
    path = _check_step_script(WORKFLOW.read_text(encoding="utf-8"))
    spec = importlib.util.spec_from_file_location("issue_check_step", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Board:
    """The comments and labels of one issue, changed only the way the script asks."""

    def __init__(self) -> None:
        self.comments: dict[int, str] = {}
        self.labels = {"type:delivery", "ready"}
        self.posts = 0

    def list_comments(self, _repo: str, _number: str) -> list[dict[str, object]]:
        return [{"id": key, "body": body} for key, body in self.comments.items()]

    def post_comment(self, _repo: str, _number: str, body: str) -> int:
        self.posts += 1
        self.comments[self.posts] = body
        return self.posts

    def edit_comment(self, _repo: str, comment_id: str, body: str) -> None:
        self.comments[int(comment_id)] = body

    def delete_comment(self, _repo: str, comment_id: str) -> None:
        del self.comments[int(comment_id)]

    def remove_label(self, _repo: str, _number: str, label: str) -> None:
        self.labels.discard(label)


def _step_runner(monkeypatch: pytest.MonkeyPatch) -> tuple[Board, Callable[[str], None]]:
    """A fake board, and a way to run the check step on one issue body."""
    step, board = _load_check_step(), Board()
    for name in ("list_comments", "post_comment", "edit_comment", "delete_comment", "remove_label"):
        monkeypatch.setattr(step, name, getattr(board, name))

    def run(body: str) -> None:
        monkeypatch.setenv("GH_REPO", "owner/repo")
        monkeypatch.setenv("ISSUE_NUMBER", "5")
        monkeypatch.setenv("ISSUE_BODY", body)
        monkeypatch.setenv("ISSUE_LABELS", ",".join(sorted(board.labels)))
        assert step.main() == 0

    return board, run


GOOD = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.

## Expected files

- shop/money.py

## Depends on

- nothing
"""

#: The same body with two faults: no reason given and no ``## Depends on`` list.
TWO_FAULTS = GOOD.replace("## Why\n\nPrices show in three ways.\n\n", "").replace(
    "## Depends on\n\n- nothing\n", ""
)
FAULTS = ("does not say why", "no Depends on list")


def test_two_faults_give_one_marked_comment_that_a_fix_removes(monkeypatch: pytest.MonkeyPatch) -> None:
    """One marked comment names both faults in its first paragraph; edits keep it one; a fix removes it."""
    board, run = _step_runner(monkeypatch)
    run(TWO_FAULTS)
    _assert_one_comment_names_every_fault(board)
    assert "ready" not in board.labels

    run(TWO_FAULTS)  # an edit that keeps both faults
    run(TWO_FAULTS.replace("## Acceptance", "## Why\n\nNeeded.\n\n## Acceptance"))  # one fault left
    assert (len(board.comments), board.posts) == (1, 1), board.comments

    run(GOOD)
    assert board.comments == {}


def _assert_one_comment_names_every_fault(board: Board) -> None:
    """The board holds one marked comment whose first paragraph names both faults."""
    (comment,) = board.comments.values()
    assert comment.endswith(MARKER), comment
    first_paragraph = comment.split("\n\n", maxsplit=1)[0]
    for fault in FAULTS:
        assert fault in first_paragraph, first_paragraph


def test_the_check_runs_on_open_edit_and_label_and_no_comment_event() -> None:
    """The workflow listens to issues opened, edited and labeled, and to no comment event."""
    events = _events(_on_block(WORKFLOW.read_text(encoding="utf-8")))
    assert sorted(events.get("issues", [])) == ["edited", "labeled", "opened"]
    assert not COMMENT_EVENTS & set(events), f"a comment event could re-fire the check: {events}"
    assert set(events) == {"issues"}, f"unexpected trigger in the issue check: {events}"
