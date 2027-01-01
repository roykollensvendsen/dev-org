"""Issue #6103: the issue whose open pull request holds the top issue runs first (BOARD-R46).

The top ready issue may be held only by another issue's open pull request,
and only while that issue may run again. The loop then starts the holder's
next attempt, whatever its priority; a holder that may not run again is
passed over, and the walk goes on down the order.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_states import IssueFacts, held_by_pr, now_of, state_of

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/{file}.py\n\n## Depends on\n\n- nothing\n"
)
Events = list[tuple[str, dict[str, object]]]


def issue(number: str, file: str, *labels: str, has_open_pr: bool = False) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "ready", *labels}),
        body=BODY.format(file=file),
        has_open_pr=has_open_pr,
    )


def board(*holder_labels: str) -> list[BoardIssue]:
    """Issue #10 at the top, held by issue #20's open draft; issue #30 shares no file."""
    return [
        issue("10", "shared", "prio:1"),
        issue("20", "shared", "prio:4", *holder_labels, has_open_pr=True),
        issue("30", "own", "prio:2"),
    ]


def picks(issues: list[BoardIssue]) -> tuple[list[str], Events]:
    """The issues one look of the loop starts, and its events."""
    events: Events = []
    started: list[str] = []

    def deliver(chosen: BoardIssue) -> str:
        started.append(chosen.external_id)
        return chosen.external_id

    loop = BoardLoop(
        fetch=lambda: list(issues),
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=60)
    return started, events


def skip_reason(events: Events, external_id: str) -> str:
    reasons = [p["reason"] for k, p in events if k == "loop.skipped" and p["external_id"] == external_id]
    return str(reasons[0])


def test_the_holder_of_the_top_issue_runs_first_whatever_its_priority() -> None:
    started, events = picks(board())

    assert started[0] == "20"
    assert "#20's open PR" in skip_reason(events, "10")


@pytest.mark.parametrize("label", ["stopped", "needs:human"])
def test_a_holder_labelled_so_it_may_not_run_is_passed_over(label: str) -> None:
    started, events = picks(board(label))

    assert started[0] == "30"
    assert "20" not in started
    assert "no live path" in skip_reason(events, "10")


def test_a_holder_out_of_attempts_is_passed_over() -> None:
    def deliver(chosen: BoardIssue) -> str:
        if chosen.external_id == "20":
            raise RuntimeError  # a failure parks issue #20 for this run
        return chosen.external_id

    loop = BoardLoop(fetch=board, deliver=deliver)
    first = loop.run_once()
    second = loop.run_once()

    assert first is not None
    assert first.external_id == "20"
    assert second is not None
    assert second.external_id == "30"


def test_the_held_issue_now_names_the_pull_request_that_holds_it() -> None:
    facts = IssueFacts(number="10", ready=True, priority=1, hold=held_by_pr("120"))
    now = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
    assert now_of(facts, state_of(facts, now=now) or "", now=now) == "○ ready, held by PR #120"
