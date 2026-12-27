"""A delivery that left no open pull request can be picked again (issue #5186)."""

from __future__ import annotations

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.board_loop.policy import RETRY_HOLD_LOOKS
from dev_org.core.unpicked_reason import started_reason

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


def _issue(*, has_open_pr: bool = False) -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", "prio:1"})
    return BoardIssue(
        external_id="5170", title="issue 5170", labels=labels, has_open_pr=has_open_pr, body=BODY
    )


class _Run:
    """A loop on a one-issue board, whose deliveries open the PRs the test says."""

    def __init__(self, opens: list[bool]) -> None:
        self.board = [_issue()]
        self.opens = opens
        self.delivered = 0
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(fetch=lambda: list(self.board), deliver=self._deliver, on_event=self._on_event)

    def _deliver(self, _chosen: BoardIssue) -> str:
        opened = self.opens[self.delivered] if self.delivered < len(self.opens) else False
        self.delivered += 1
        self.board[0] = _issue(has_open_pr=opened)
        return "done"

    def _on_event(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))

    def looks(self, count: int) -> None:
        for _ in range(count):
            self.loop.run_once()

    def reasons(self, kind: str = "loop.skipped") -> list[object]:
        return [payload["reason"] for event, payload in self.events if event == kind]


def test_a_delivery_with_no_pr_is_picked_again_after_the_retry_hold() -> None:
    run = _Run(opens=[False, True])
    run.looks(1)
    assert run.delivered == 1
    run.looks(RETRY_HOLD_LOOKS)
    assert run.delivered == 2
    assert any(kind == "loop.retry" for kind, _ in run.events)


def test_a_delivery_whose_pr_was_closed_is_picked_again() -> None:
    run = _Run(opens=[True, True])
    run.looks(2)
    assert run.delivered == 1
    assert "already delivered in this run; it waits for its open pull request" in run.reasons()
    run.board[0] = _issue(has_open_pr=False)  # the pull request was closed as partial
    run.looks(RETRY_HOLD_LOOKS + 1)
    assert run.delivered == 2


def test_the_wait_reason_names_the_open_pr_only_while_one_is_open() -> None:
    waiting = started_reason(running=False, attempts=None, reasons=[], open_pr=True)
    assert waiting == "already delivered in this run; it waits for its open pull request"
    released = started_reason(running=False, attempts=None, reasons=[], open_pr=False)
    assert "pull request" in released
    assert "waits for" not in released


def test_an_issue_delivered_empty_twice_is_parked_and_not_looped() -> None:
    run = _Run(opens=[False, False])
    run.looks(1 + RETRY_HOLD_LOOKS + 6)
    assert run.delivered == 2
    parked = run.reasons("loop.parked")
    assert parked == ["parked for this run after 2 deliveries that left no open pull request"]
    assert parked[0] in run.reasons()
