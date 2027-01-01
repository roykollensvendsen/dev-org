"""Issue #4169: while a lane stands idle, the groom prepares the next issue for busy lanes too.

On 25 December 9 lanes stood 48% busy while 47 issues waited for the ready
label. The groom prepared one issue per lane idle at that moment, so a busy
lane that finished found nothing ready and stood idle in its turn.
"""

from __future__ import annotations

import threading

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Depends on\n\n- nothing\n"
FILES = "\n## Expected files\n\n- src/dev_org/one.py\n"


def _issue(number: str, *labels: str, body: str = BODY) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=body)


#: One issue the loop can start, and three that wait to be split.
BOARD = [
    _issue("4171", "ready", "type:delivery", "prio:1", body=BODY + FILES),
    *(_issue(str(n), "ready", "type:delivery", "prio:2", "needs:split") for n in (4172, 4173, 4174)),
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
        fetch=lambda: list(BOARD), deliver=deliver, on_event=lambda _k, _p: None, max_concurrent=lanes
    )
    loop.idle_groom = propose
    try:
        loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    finally:
        release.set()
    return started, proposals


def test_the_groom_prepares_the_next_issue_of_a_busy_lane_too() -> None:
    started, proposals = _one_round(3)

    assert started == ["4171"]
    assert proposals == ["4172", "4173", "4174"]
