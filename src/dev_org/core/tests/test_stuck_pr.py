"""A red, conflicted pull request that no delivery holds goes back to one (issue #6280).

On 31 December PR #6236 (issue #6227) failed its checks at 05.13 UTC, then
conflicted with main, and no delivery worked on it. Below the open pull
request limit the loop skipped issue #6227 with "it already has an open PR"
for over an hour. These tests replay that board through the loop's own look.
"""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop, stuck_from
from dev_org.core.board.loop.board_loop.open_pr_limit import MEND_HEADING, RED_CHECK, StuckPr
from dev_org.core.merge.gate.stuck_pr import HANDBACK_EVENT, MAX_HANDBACKS, StuckHandbacks
from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]


def new_slice(number: str, **fields: object) -> BoardIssue:
    """A ready delivery issue with its own expected file."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/f{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, **fields)  # type: ignore[arg-type]


def pr_6236_row() -> dict[str, object]:
    """PR #6236 as ``gh pr list`` printed it: ready, red on its checks, and in conflict with main."""
    return {
        "number": 6236,
        "isDraft": False,
        "body": "## Intent\n\nAdd the step.\n\nCloses #6227",
        "createdAt": "2026-12-31T04:40:00Z",
        "mergeable": "CONFLICTING",
        "statusCheckRollup": [{"name": "checks (3.14)", "conclusion": "FAILURE"}],
    }


class _Clock:
    """A clock the test moves by hand, in seconds."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _board() -> list[BoardIssue]:
    """Issue #6227 held by its open PR #6236, and one fresh ready issue beside it."""
    return [new_slice("6227", has_open_pr=True, has_ready_pr=True), new_slice("6300")]


def _loop(events: Events, clock: _Clock, held: dict[str, str] | None = None) -> BoardLoop:
    loop = BoardLoop(
        fetch=_board,
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        held_issues=None if held is None else (lambda: held),
        clock=clock,
    )
    loop.stuck_prs = lambda: stuck_from([pr_6236_row()])
    return loop


def _handbacks(events: Events) -> list[dict[str, object]]:
    return [payload for kind, payload in events if kind == HANDBACK_EVENT]


def test_the_6236_case_goes_back_to_a_delivery_below_the_limit() -> None:
    events: Events = []
    chosen = _loop(events, _Clock()).run_once()
    assert chosen is not None
    assert chosen.external_id == "6227"
    assert chosen.continues_own_pr
    assert f"{MEND_HEADING}\n\nPR #6236 is {RED_CHECK}." in chosen.body


def test_each_handback_is_journaled_with_the_pr_the_issue_and_the_reason() -> None:
    events: Events = []
    _loop(events, _Clock()).run_once()
    assert _handbacks(events) == [{"external_id": "6227", "pr": "6236", "reason": RED_CHECK, "handback": 1}]


def test_a_pr_a_live_delivery_holds_is_left_to_it() -> None:
    events: Events = []
    chosen = _loop(events, _Clock(), held={"6227": "a live session holds it"}).run_once()
    assert chosen is not None
    assert chosen.external_id == "6300"
    assert _handbacks(events) == []


def test_a_handed_back_pr_waits_a_delivery_limit_before_it_goes_back_again() -> None:
    events: Events = []
    clock = _Clock()
    loop = _loop(events, clock)
    assert loop.run_once() is not None
    clock.now += 60.0  # the mend ended a minute later without fixing the PR
    second = loop.run_once()
    assert second is not None
    assert second.external_id == "6300"
    assert len(_handbacks(events)) == 1


def test_a_board_without_an_open_pr_never_asks_for_stuck_prs() -> None:
    """Main went red when every look asked GitHub, even with no open PR on the board (PR #6298)."""
    asked: list[str] = []

    def stuck_prs() -> list[StuckPr]:
        asked.append("asked")
        return []

    loop = BoardLoop(
        fetch=lambda: [new_slice("6300")], deliver=lambda _chosen: None, on_event=lambda *_: None
    )
    loop.stuck_prs = stuck_prs
    chosen = loop.run_once()
    assert chosen is not None
    assert chosen.external_id == "6300"
    assert asked == []


def test_a_pr_goes_back_at_most_the_handback_limit() -> None:
    clock = _Clock()
    handbacks = StuckHandbacks(clock)
    events: Events = []
    for _ in range(MAX_HANDBACKS):
        assert handbacks.due("6236")
        handbacks.record(issue="6227", pr="6236", why=RED_CHECK, emit=lambda k, p: events.append((k, p)))
        clock.now += handbacks.wait
    assert not handbacks.due("6236")
    assert [p["handback"] for p in _handbacks(events)] == [1, 2, 3]
