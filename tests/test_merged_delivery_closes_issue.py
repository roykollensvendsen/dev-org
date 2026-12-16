"""An open issue whose pull request already merged is closed, not picked (issue #1192).

On 16 December PR #1163 merged with a draft's text, so issue #1149 stayed
open and the loop picked it again two hours later. A loop now reads the
closed pull requests before it picks: a merged one from the issue's own
branch closes the issue; one closed without merging leaves it pickable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.test_board_loop import issue as board_issue

from dev_org.core.board_loop import BoardLoop
from dev_org.core.delivery import branch_for_pick
from dev_org.core.merged_delivery import CLOSED_DELIVERED, close_delivered, closing_fetch

if TYPE_CHECKING:
    from collections.abc import Mapping

    from dev_org.core.board import BoardIssue


def _issue(number: int) -> BoardIssue:
    """A ready slice the loop would pick, as the board shows it."""
    return board_issue(f"GH-{number}")


class FakeGitHub:
    """Closed pull requests by branch, and a record of the issues it closed."""

    def __init__(self, prs: list[Mapping[str, object]]) -> None:
        self.prs = prs
        self.closed: list[tuple[str, str]] = []

    def read_closed(self) -> list[Mapping[str, object]]:
        return self.prs

    def close(self, external_id: str, comment: str) -> None:
        self.closed.append((external_id, comment))


Events = list[tuple[str, dict[str, object]]]


def _loop(issue: BoardIssue, github: FakeGitHub) -> tuple[BoardLoop, list[BoardIssue], Events]:
    delivered: list[BoardIssue] = []
    events: Events = []

    def emit(event_type: str, payload: dict[str, object]) -> None:
        events.append((event_type, payload))

    loop = BoardLoop(
        fetch=closing_fetch(lambda: [issue], read_closed=github.read_closed, close=github.close, emit=emit),
        deliver=delivered.append,
        on_event=emit,
    )
    return loop, delivered, events


def test_issue_with_merged_pr_is_closed_and_not_picked() -> None:
    """AC1/AC3: a merged PR from the issue's branch closes it, names the PR, and starts no attempt."""
    issue = _issue(1149)
    github = FakeGitHub([{"number": "1163", "branch": branch_for_pick(issue), "merged": True}])
    loop, delivered, events = _loop(issue, github)

    chosen = loop.run_once()

    assert chosen is None
    assert delivered == []
    assert [external_id for external_id, _ in github.closed] == ["GH-1149"]
    assert "PR #1163" in github.closed[0][1]
    closed = [payload for kind, payload in events if kind == CLOSED_DELIVERED]
    assert closed == [{"external_id": "GH-1149", "issue": "GH-1149", "pr": "1163"}]
    assert not any(kind == "loop.picked" for kind, _ in events)


def test_issue_with_only_closed_draft_is_picked() -> None:
    """AC2/AC3: a draft closed without merging leaves the issue to be picked as before."""
    issue = _issue(1150)
    github = FakeGitHub(
        [{"number": "1170", "branch": branch_for_pick(issue), "merged": False, "draft": True}]
    )
    loop, delivered, events = _loop(issue, github)

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "GH-1150"
    assert delivered == [issue]
    assert github.closed == []
    assert not any(kind == CLOSED_DELIVERED for kind, _ in events)


def test_merged_pr_on_another_branch_changes_nothing() -> None:
    """Only the issue's own branch counts: another issue's merged PR leaves it open."""
    issue = _issue(1151)
    github = FakeGitHub([{"number": "1180", "branch": "devorg/9999-other", "merged": True}])

    left = close_delivered([issue], read_closed=github.read_closed, close=github.close, emit=lambda *_: None)

    assert left == [issue]
    assert github.closed == []


def test_unreadable_pull_requests_leave_the_board_as_it_was() -> None:
    """A failed read of the closed pull requests keeps every issue, as before this guard."""
    issue = _issue(1152)

    def broken() -> list[Mapping[str, object]]:
        msg = "GitHub is down"
        raise RuntimeError(msg)

    left = close_delivered([issue], read_closed=broken, close=lambda *_: None, emit=lambda *_: None)

    assert left == [issue]
