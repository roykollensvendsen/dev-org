"""The loop picks the lowest priority number first, then the lowest issue number (BOARD-R15, issue #5974).

Each test runs the board loop's own look, with its default choosing rule, once per
pick, so a later change to the selection that reorders picks fails here.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue


def _slice(
    number: str, prio: int, *, labels: frozenset[str] = frozenset({"ready", "type:delivery"})
) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/file_{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number, title=f"Issue {number}", labels=labels | {f"prio:{prio}"}, body=body
    )


def _ready_board() -> list[BoardIssue]:
    return [_slice("30", 2), _slice("10", 3), _slice("20", 1), _slice("15", 1)]


def _picks(board: list[BoardIssue]) -> list[str]:
    """Run the loop's look until it picks nothing, and return the issues in the order it delivered them.

    A delivered issue comes back on the next look with its open pull request, as it would from GitHub.
    """
    delivered: list[str] = []

    def deliver(chosen: BoardIssue) -> None:
        delivered.append(chosen.external_id)
        board[:] = [replace(issue, has_open_pr=issue.has_open_pr or issue == chosen) for issue in board]

    loop = BoardLoop(fetch=lambda: list(board), deliver=deliver)
    for _ in range(len(board) + 1):
        if loop.run_once() is None:
            break
    return delivered


def test_ready_issues_are_picked_by_priority_then_issue_number() -> None:
    assert _picks(_ready_board()) == ["15", "20", "30", "10"]


def test_an_epic_or_a_not_ready_issue_on_top_is_never_picked() -> None:
    epic = _slice("1", 1, labels=frozenset({"ready", "type:epic"}))
    not_ready = _slice("2", 1, labels=frozenset({"type:delivery"}))

    assert _picks([epic, not_ready, *_ready_board()]) == ["15", "20", "30", "10"]
