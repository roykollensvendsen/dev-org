"""A red or sent-back pull request is fixed before new work starts (issue #6675).

On 01.01 five of the loop's own pull requests were red or drafted, some for
over four hours, while the loop kept picking new issues for every free lane.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import Review, ReviewRetry, SentBack
from dev_org.model.board.board import BoardIssue, pick


def _body(path: str) -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )


def _issue(number: str, prio: int, path: str, *, has_open_pr: bool = False) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", f"prio:{prio}"}),
        has_open_pr=has_open_pr,
        body=_body(path),
    )


RED = Review(
    state="CHANGES_REQUESTED", submitted_at="2027-01-01T11:42:00Z", body="CI is red.", review_id="c1"
)


class _Board:
    """A loop on a board where issue #6641 is delivered, then drafted red, as a new issue appears."""

    def __init__(self) -> None:
        self.board = [_issue("6641", 2, "src/a.py")]
        self.delivered: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(fetch=lambda: list(self.board), deliver=self._deliver, on_event=self._note)
        self.loop.review_retry = ReviewRetry(source=self._sent_back)

    def _deliver(self, chosen: BoardIssue) -> object:
        self.delivered.append(chosen.external_id)
        self.board = [_issue("6641", 2, "src/a.py", has_open_pr=True), _issue("6650", 1, "src/b.py")]
        return {"pr": "6642", "draft": True}

    def _sent_back(self, issue: BoardIssue) -> SentBack | None:
        return SentBack(pr="6642", review=RED) if issue.external_id == "6641" else None

    def _note(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))


def test_a_free_lane_fixes_the_red_pull_request_before_a_new_issue() -> None:
    """The red PR's issue has the lower priority, yet it goes first; the new issue follows."""
    run = _Board()
    run.loop.run_once()  # delivers issue #6641, whose PR then turns red and is drafted
    run.loop.run_once()
    assert run.delivered == ["6641", "6641"]


def test_the_pick_order_puts_a_sent_back_fix_before_any_new_issue() -> None:
    new = _issue("10", 1, "src/b.py")
    fix = replace(_issue("20", 3, "src/a.py"), continues_own_pr=True)
    chosen = pick([new, fix])
    assert chosen is not None
    assert chosen.external_id == "20"
