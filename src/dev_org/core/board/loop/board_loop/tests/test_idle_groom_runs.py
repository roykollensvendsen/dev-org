"""Issue #1836: an idle lane grooms a split-waiting issue, or says why not.

On 19 December the loop had a free lane and picked nothing, while issues
#1192, #1587 and #1558 waited with "it must be split first". The groom never
ran: a ready issue the selection had skipped still counted as eligible.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.plan.groom.idle_groom_round import (
    NO_LANE,
    NO_STEP,
    NOTHING_TO_GROOM,
    groom_after_empty_look,
)
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from dev_org.model.backlog.backlog_groom import GroomNeed, Propose

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
Events = list[tuple[str, dict[str, object]]]


def issue(number: str, *labels: str) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2", *labels}),
        body=BODY,
    )


def nothing_picked(candidates: list[BoardIssue], **kwargs: object) -> BoardIssue | None:
    """The selection of 19 December: the one ready issue overlaps a running lane."""
    on_skip = kwargs["on_skip"]
    for candidate in candidates:
        if "needs:split" not in candidate.labels:
            on_skip(candidate, "its files overlap a running lane")  # type: ignore[operator]
    return None


def one_round(issues: list[BoardIssue], proposer: Propose | None) -> tuple[list[str], Events]:
    started: list[str] = []
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: list(issues),
        deliver=lambda chosen: started.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.select_fn = nothing_picked
    loop.idle_groom = proposer
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=60)
    return started, events


def test_an_idle_lane_grooms_the_split_waiting_issue() -> None:
    needs: list[GroomNeed] = []

    def proposer(need: GroomNeed) -> bool:
        needs.append(need)
        return True

    board = [issue("1800"), issue("1192", "needs:split", "prio:1"), issue("1587", "needs:split")]
    started, events = one_round(board, proposer)

    assert started == []
    assert ("loop.no_eligible", {"open": ["1800", "1192", "1587"], "blockers": []}) in events
    # The higher priority first; the second idle lane takes the next one (issue #3673).
    assert [(n.issue.external_id, n.kind) for n in needs] == [("1192", "split"), ("1587", "split")]
    assert ("backlog.split_proposed", {"external_id": "1192", "title": "issue 1192"}) in events


def test_a_round_without_a_groom_step_says_so() -> None:
    _, events = one_round([issue("1192", "needs:split")], None)

    assert ("backlog.groom_skipped", {"reason": NO_STEP}) in events


def test_a_round_that_could_groom_but_did_not_names_its_reason() -> None:
    events: Events = []

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    def never(_need: GroomNeed) -> bool:
        raise AssertionError

    assert groom_after_empty_look([issue("1192", "needs:split")], never, record, lane_free=False) is None
    assert groom_after_empty_look([issue("1800")], never, record, lane_free=True) is None
    assert events == [
        ("backlog.groom_skipped", {"reason": NO_LANE}),
        ("backlog.groom_skipped", {"reason": NOTHING_TO_GROOM}),
    ]
