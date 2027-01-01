"""Issue #4065: a look that starts one delivery still grooms for the lanes it left idle.

On 25 December 8 lanes stood 47% busy while 74 issues waited for the ready
label. The groom ran only after a look that started nothing, so a look that
started one delivery and left seven lanes free groomed nothing at all.
"""

from __future__ import annotations

import threading

from dev_org.core.board.loop import limits
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Depends on\n\n- nothing\n"
FILES = "\n## Expected files\n\n- src/dev_org/one.py\n"


def _issue(number: str, *labels: str, body: str = BODY) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=body)


#: One issue the loop can start, and three that wait to be split.
BOARD = [
    _issue("4101", "ready", "type:delivery", "prio:1", body=BODY + FILES),
    *(_issue(str(n), "ready", "type:delivery", "prio:2", "needs:split") for n in (4102, 4103, 4104)),
]


def _one_round(lanes: int) -> tuple[list[str], list[str]]:
    started: list[str] = []
    proposals: list[str] = []
    release = threading.Event()

    def deliver(issue: BoardIssue) -> None:
        started.append(issue.external_id)
        release.wait(5)

    def propose(need: object) -> bool:
        proposals.append(need.issue.external_id)  # type: ignore[attr-defined]
        return True

    loop = BoardLoop(
        fetch=lambda: list(BOARD),
        deliver=deliver,
        on_event=lambda _kind, _payload: None,
        max_concurrent=lanes,
    )
    loop.idle_groom = propose
    try:
        loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    finally:
        release.set()
    return started, proposals


def test_a_look_that_starts_one_delivery_grooms_one_issue_per_lane_left_idle() -> None:
    started, proposals = _one_round(4)

    assert started == ["4101"]
    assert proposals == ["4102", "4103", "4104"]


def test_a_look_that_fills_every_lane_grooms_nothing() -> None:
    started, proposals = _one_round(1)

    assert started == ["4101"]
    assert proposals == []


def test_a_pick_leaves_lanes_to_groom_only_while_free_lanes_remain() -> None:
    assert limits.grooms_after_pick(None, 8, running=1)
    assert not limits.grooms_after_pick(None, 8, running=8)
