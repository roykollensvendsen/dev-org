"""An issue whose open pull request waits with ``needs:human`` is not delivered again (issue #6790).

On 02.01 PR #6781 was green but carried ``needs:human``, so the merge pass
left it alone; the loop started issue #6756 again and opened PR #6786. These
tests build the board the way the GitHub read does, from the open pull requests.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_holds import pr_claims, prs_waiting_on_human
from dev_org.model.names.branches import issue_number_from_branch

Events = list[tuple[str, dict[str, object]]]

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/one.py\n\n## Depends on\n\n- nothing\n"
)
ISSUE = BoardIssue(
    external_id="6756", title="Issue 6756", labels=frozenset({"type:delivery", "prio:2", "ready"}), body=BODY
)
WAITING_PR: dict[str, object] = {
    "number": 6781,
    "headRefName": "devorg/6756-owner-only-commands",
    "body": "Closes #6756",
    "isDraft": False,
    "labels": [{"name": "needs:human"}],
    "files": [],
}


def _branch_issue(branch: str) -> str:
    return issue_number_from_branch(branch) or ""


def _read(prs: list[dict[str, object]]) -> list[BoardIssue]:
    """The stand-in board as the GitHub read builds it from the open pull requests."""
    held, ready = pr_claims(prs, branch_issue=_branch_issue)
    waiting = prs_waiting_on_human(prs, branch_issue=_branch_issue)
    key = ISSUE.external_id
    return [
        replace(
            ISSUE,
            has_open_pr=key in held,
            has_ready_pr=key in ready,
            human_wait_pr=waiting.get(key, ""),
        )
    ]


def _look(loop: BoardLoop) -> BoardIssue | None:
    return loop.run_once()


def _loop(board: list[list[BoardIssue]], events: Events) -> BoardLoop:
    return BoardLoop(
        fetch=lambda: list(board[0]),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def _reasons(events: Events) -> list[str]:
    return [str(p["reason"]) for kind, p in events if kind == "loop.skipped" and p["external_id"] == "6756"]


def test_an_issue_is_skipped_while_its_pr_waits_on_a_human_and_picked_once_it_is_closed() -> None:
    """AC1, AC2: skipped with the reason while PR #6781 waits; picked after it is closed unmerged."""
    events: Events = []
    board = [_read([WAITING_PR])]
    loop = _loop(board, events)

    assert _look(loop) is None
    assert "PR #6781 waits for a human (needs:human)" in _reasons(events)

    board[0] = _read([])  # PR #6781 closed without merging: no open pull request is left
    chosen = _look(loop)

    assert chosen is not None
    assert chosen.external_id == "6756"


def test_a_freed_copy_of_the_issue_still_waits_for_the_human() -> None:
    """AC1: a copy whose open PR some step set aside still waits while that PR carries needs:human."""
    events: Events = []
    freed = replace(_read([WAITING_PR])[0], has_open_pr=False, has_ready_pr=False)
    loop = _loop([[freed]], events)

    assert _look(loop) is None
    assert "PR #6781 waits for a human (needs:human)" in _reasons(events)


def test_a_pr_without_the_label_sets_no_human_wait() -> None:
    """The board read names only an open pull request that carries ``needs:human``."""
    plain = {**WAITING_PR, "labels": [{"name": "ready"}]}

    assert prs_waiting_on_human([plain], branch_issue=_branch_issue) == {}
    assert prs_waiting_on_human([WAITING_PR], branch_issue=_branch_issue) == {"6756": "6781"}
