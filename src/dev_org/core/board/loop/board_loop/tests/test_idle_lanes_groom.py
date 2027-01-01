"""Issue #3673: idle lanes raise the supply of ready work, one issue each.

On 24 December 8 lanes stood 46% busy while 48 issues waited for the ready
label. The idle groom prepared one issue a round, so free lanes stayed free.
Now one round prepares one issue per idle lane.
"""

from __future__ import annotations

from dev_org.core.board.loop import limits
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Depends on\n\n- nothing\n"


def _issue(number: str, *labels: str) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=BODY)


#: Four issues waiting to be split, none of them startable.
BOARD = [_issue(str(n), "ready", "type:delivery", "prio:2", "needs:split") for n in (3701, 3702, 3703, 3704)]


def _run_one_round(lanes: int) -> list[str]:
    proposals: list[str] = []

    def propose(need: object) -> bool:
        proposals.append(need.issue.external_id)  # type: ignore[attr-defined]
        return True

    loop = BoardLoop(
        fetch=lambda: list(BOARD),
        deliver=lambda _issue: None,
        on_event=lambda _kind, _payload: None,
        max_concurrent=lanes,
    )
    loop.idle_groom = propose
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=0)
    return proposals


def test_one_idle_round_prepares_one_issue_per_free_lane() -> None:
    assert _run_one_round(3) == ["3701", "3702", "3703"]


def test_one_free_lane_still_prepares_one_issue() -> None:
    assert _run_one_round(1) == ["3701"]


def test_the_groom_count_is_every_lane_while_one_stands_free() -> None:
    assert limits.grooms_for(None, 8, running=3) == 8
    assert limits.grooms_for(None, 4, running=6) == 0
