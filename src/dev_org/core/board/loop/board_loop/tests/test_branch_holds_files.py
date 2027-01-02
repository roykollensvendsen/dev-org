"""A pushed dev-org branch with no pull request holds the files it changed (issue #6854).

PR #6101 made an open pull request hold its files. A branch dev-org pushed
but opened no pull request for held none, so a second issue could start on
the same files. The board read names those files on the branch's issue; these
tests replay the loop's pick around them.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]


def _slice(number: str, path: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"type:delivery", "prio:2", "ready"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body)


def _loop(board: list[BoardIssue], events: Events) -> BoardLoop:
    return BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def _skip_reason(events: Events, number: str) -> str:
    reasons = [
        str(p["reason"]) for kind, p in events if kind == "loop.skipped" and p["external_id"] == number
    ]
    return reasons[-1] if reasons else ""


def _branch_holder(number: str, path: str) -> BoardIssue:
    """An issue whose pushed branch changed ``path``, with no pull request, and which is not ready."""
    holder = _slice(number, "src/own.py")
    return replace(holder, labels=frozenset({"type:delivery", "prio:1"}), branch_files=frozenset({path}))


def test_a_bare_pushed_branch_holds_an_issue_that_expects_its_files() -> None:
    """AC1: the ready issue is held, and its reason names the branch's issue and the shared file."""
    events: Events = []
    board = [_branch_holder("6800", "src/a.py"), _slice("6801", "src/a.py")]

    assert _loop(board, events).run_once() is None

    reason = _skip_reason(events, "6801")
    assert "#6800's pushed branch" in reason
    assert "src/a.py" in reason


def test_the_held_issue_is_picked_at_the_next_look_once_the_branch_holds_nothing() -> None:
    """AC2: the branch is deleted, or its pull request merged or closed: the next read names no files."""
    events: Events = []
    board = [_branch_holder("6800", "src/a.py"), _slice("6801", "src/a.py")]
    loop = _loop(board, events)
    assert loop.run_once() is None

    board[0] = replace(board[0], branch_files=frozenset())
    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "6801"


def test_an_issue_with_other_files_starts_beside_the_branch() -> None:
    """Only an overlapping issue waits; one with other files is picked."""
    events: Events = []
    board = [_branch_holder("6800", "src/a.py"), _slice("6801", "src/a.py"), _slice("6802", "src/b.py")]

    chosen = _loop(board, events).run_once()

    assert chosen is not None
    assert chosen.external_id == "6802"


def test_the_branch_never_holds_its_own_issue() -> None:
    """The branch's own issue may take its next attempt on the branch it pushed."""
    events: Events = []
    own = replace(_slice("6800", "src/a.py"), branch_files=frozenset({"src/a.py"}))

    chosen = _loop([own], events).run_once()

    assert chosen is not None
    assert chosen.external_id == "6800"
