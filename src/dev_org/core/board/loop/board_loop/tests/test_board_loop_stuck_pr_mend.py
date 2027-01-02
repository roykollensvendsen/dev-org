"""At the open pull request limit a free lane mends a stuck pull request (issue #4732).

Nothing sent these pull requests back: they are red on a required check, in
conflict with main, or red after their rerun. The loop's own look takes the
oldest one, leaves a green one waiting for its checks alone, and names each
it could not take when its lane stays idle.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.open_pr_limit import (
    BEHIND_IN_CONFLICT,
    MEND_HEADING,
    RED_CHECK,
    StuckPr,
)
from dev_org.core.board.loop.limits import DEFAULT_OPEN_PR_LIMIT
from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]


def _slice(number: str, **fields: object) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/f{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, **fields)  # type: ignore[arg-type]


def _board() -> list[BoardIssue]:
    count = DEFAULT_OPEN_PR_LIMIT
    holders = [_slice(str(100 + n), has_open_pr=True, has_ready_pr=True) for n in range(count)]
    return [*holders, _slice("1")]


def _loop(stuck: list[StuckPr], events: Events, held: dict[str, str] | None = None) -> BoardLoop:
    loop = BoardLoop(
        fetch=_board,
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        held_issues=None if held is None else (lambda: held),
    )
    loop.stuck_prs = lambda: stuck
    return loop


def _named_skips(events: Events) -> list[dict[str, object]]:
    return [p for kind, p in events if kind == "loop.skipped" and "pr" in p]


def test_at_the_limit_a_lane_takes_the_oldest_red_pr_nothing_sent_back() -> None:
    events: Events = []
    stuck = [
        StuckPr("105", "205", BEHIND_IN_CONFLICT, opened_at="2026-12-26T09:00:00Z"),
        StuckPr("103", "203", RED_CHECK, opened_at="2026-12-26T08:00:00Z"),
    ]
    chosen = _loop(stuck, events).run_once()
    assert chosen is not None
    assert chosen.external_id == "103"
    assert chosen.continues_own_pr
    assert not chosen.has_ready_pr
    assert f"{MEND_HEADING}\n\nPR #203 is {RED_CHECK}." in chosen.body
    assert _named_skips(events) == []


def test_at_the_limit_a_green_pr_waiting_for_its_checks_is_left_alone() -> None:
    events: Events = []
    assert _loop([], events).run_once() is None
    assert not [p for kind, p in events if kind == "loop.started"]
    assert _named_skips(events) == []


def test_an_idle_lane_at_the_limit_names_the_stuck_pr_and_why() -> None:
    events: Events = []
    stuck = [StuckPr("103", "203", RED_CHECK)]
    assert _loop(stuck, events, held={"103": "a live session holds it"}).run_once() is None
    skips = _named_skips(events)
    assert [(p["external_id"], p["pr"]) for p in skips] == [("103", "203")]
    assert skips[0]["reason"] == f"PR #203 is {RED_CHECK}, but no lane took it: a live session holds it"


def test_a_stuck_pr_whose_issue_is_malformed_is_named_with_the_fault() -> None:
    """The gate's own words, not "the selection left it waiting" (issue #6967)."""
    events: Events = []
    loop = _loop([StuckPr("103", "203", RED_CHECK)], events)
    board = [replace(one, body=f"Part of epic #999\n\n{one.body}") for one in _board()]
    loop.fetch = lambda: board
    assert loop.run_once() is None
    reason = f"PR #203 is {RED_CHECK}, but no lane took it: #999 is not an epic"
    assert [p["reason"] for p in _named_skips(events)] == [reason]
