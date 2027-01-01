"""A delivery that left no open pull request can be picked again (issue #5186)."""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.policy import RETRY_HOLD_LOOKS
from dev_org.core.board.loop.board_loop.without_pr import UNSEEN_LOOKS
from dev_org.core.merge.gate.review_retry import Review, ReviewRetry, SentBack
from dev_org.model.board.board import BoardIssue

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
READY = BoardIssue(
    external_id="5216",
    title="main is red",
    labels=frozenset({"ready", "type:delivery", "prio:1", "red-main"}),
    body=BODY,
)


class _TimedOutError(Exception):
    """A failure with the reason code that earns an issue its one retry."""

    reason = "timeout"


class _Run:
    """A loop on a board with one issue; each delivery ends as the test's list says.

    A string is the pull request the delivery opens, None a delivery that opens
    none, and an exception a delivery that fails.
    """

    def __init__(self, *ends: str | Exception | None, board_shows: bool = True) -> None:
        self.board = [READY]
        self.ends = list(ends)
        self.board_shows = board_shows
        self.delivered = 0
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(fetch=lambda: list(self.board), deliver=self._deliver, on_event=self._on_event)

    def _deliver(self, _chosen: BoardIssue) -> object:
        end = self.ends[self.delivered]
        self.delivered += 1
        if isinstance(end, Exception):
            raise end
        self.show_pr(is_open=end is not None and self.board_shows)
        return {"pr": end, "draft": True} if end else {"outcome": "no_change"}

    def _on_event(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))

    def show_pr(self, *, is_open: bool) -> None:
        self.board[0] = replace(READY, has_open_pr=is_open)

    def looks(self, count: int) -> None:
        for _ in range(count):
            self.loop.run_once()

    def said(self, kind: str, key: str = "reason") -> list[object]:
        return [payload[key] for event, payload in self.events if event == kind]


def test_a_red_main_issue_delivered_with_no_change_is_picked_again_after_the_hold() -> None:
    """Issue #5216 on 27 December: main stayed red, so no merge ever restarted the loop."""
    run = _Run(None, "9")
    run.looks(RETRY_HOLD_LOOKS)
    assert run.delivered == 1
    run.looks(1)
    assert run.delivered == 2
    assert run.said("loop.retry", "line") == ["its delivery opened no pull request"]


def test_the_wait_names_the_open_pr_and_ends_when_it_is_closed() -> None:
    waiting = "already delivered in this run; it waits for its open PR #9"
    run = _Run("9", "10")
    run.looks(3)
    assert run.delivered == 1
    assert run.said("loop.skipped") == [waiting, waiting]
    run.show_pr(is_open=False)
    run.looks(RETRY_HOLD_LOOKS)
    assert waiting not in run.said("loop.skipped")[2:]
    run.looks(1)
    assert run.delivered == 2
    assert run.said("loop.retry", "line") == ["its PR #9 is no longer open"]


def test_a_delivery_with_no_pr_is_never_said_to_wait_for_one() -> None:
    run = _Run(None, None)
    run.looks(RETRY_HOLD_LOOKS + 4)
    assert run.said("loop.skipped")
    assert not [reason for reason in run.said("loop.skipped") if "waits for its" in str(reason)]


def test_a_board_that_does_not_show_the_new_pr_yet_starts_no_second_delivery() -> None:
    """A board read just before the delivery ended leaves its pull request out."""
    run = _Run("9", "10", board_shows=False)
    run.looks(UNSEEN_LOOKS)
    assert run.delivered == 1
    assert set(run.said("loop.skipped")) == {
        "already delivered in this run; the board does not show its PR #9 yet"
    }
    run.looks(RETRY_HOLD_LOOKS + 1)
    assert run.delivered == 2


def test_an_issue_that_failed_once_is_still_freed_when_its_pr_closes() -> None:
    run = _Run(_TimedOutError("the engine timed out"), "9", "10")
    run.looks(RETRY_HOLD_LOOKS + 2)
    assert run.delivered == 2
    assert run.said("loop.skipped")[-1] == "already delivered in this run; it waits for its open PR #9"
    run.show_pr(is_open=False)
    run.looks(RETRY_HOLD_LOOKS + 1)
    assert run.delivered == 3


def test_a_sent_back_issue_whose_draft_is_still_open_is_not_freed() -> None:
    """A sent-back issue's copy hides its open draft, which must not read as a closed one."""
    review = Review(
        state="CHANGES_REQUESTED", submitted_at="2026-12-27T15:00:00Z", author="roy", body="Mend."
    )
    run = _Run("9", "9", "9")
    run.loop.review_retry = ReviewRetry(source=lambda _issue: SentBack(pr="9", review=review))
    run.looks(RETRY_HOLD_LOOKS + 6)
    assert run.delivered == 2
    assert not run.said("loop.retry", "line")


def test_an_issue_delivered_empty_twice_is_parked_and_not_looped() -> None:
    run = _Run(None, None)
    run.looks(RETRY_HOLD_LOOKS + 8)
    assert run.delivered == 2
    reason = "parked for this run after 2 empty deliveries that opened no pull request"
    assert run.said("loop.parked") == [reason]
    assert run.said("loop.skipped")[-1] == reason


def test_closed_pull_requests_do_not_count_as_empty_deliveries() -> None:
    run = _Run("9", "10", "11")
    for _ in range(2):
        run.looks(2)
        run.show_pr(is_open=False)
        run.looks(RETRY_HOLD_LOOKS)
    run.looks(1)
    assert run.delivered == 3
    assert not run.said("loop.parked")
