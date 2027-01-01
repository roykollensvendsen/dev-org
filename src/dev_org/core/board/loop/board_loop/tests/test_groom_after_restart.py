"""Issue #3628: the groomer works whenever the lanes stand idle.

On 24 December the loop wrote 220 empty looks with lanes free, while the
groom wrote only "no lane is free". The cause: the groom asked the delivery
cap, and that counts the lanes a draining loop still finishes after a
restart. The look itself goes on when that loop holds every lane (issue
#3174), so it found nothing to start, and the groom never ran.
"""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.plan.groom.idle_groom_round import NO_LANE, groom_after_empty_look
from dev_org.model.board.board import BoardIssue

BODY = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Depends on\n\n- nothing\n"


def _issue(number: str, *labels: str) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"issue {number}", labels=frozenset(labels), body=BODY)


#: The board of 24.12 06.51 UTC in small: an issue held back for its missing files,
#: one waiting to be split, one without the ready label, and an epic.
MORNING_BOARD = [
    _issue("3601", "ready", "type:delivery", "prio:2"),
    _issue("3602", "ready", "type:delivery", "prio:1", "needs:split"),
    _issue("3603", "type:delivery", "prio:2"),
    _issue("3604", "type:epic"),
]


def _loop_after_a_restart(events: list[tuple[str, dict[str, object]]], proposals: list[str]) -> BoardLoop:
    """A fresh loop beside a draining one that still names all four lanes."""

    def propose(need: object) -> bool:
        proposals.append(need.issue.external_id)  # type: ignore[attr-defined]
        return True

    loop = BoardLoop(
        fetch=lambda: list(MORNING_BOARD),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=4,
        held_issues=lambda: {"3500": "draining loop 1"},
        held_lanes=lambda: {"a", "b", "c", "d"},
    )
    loop.idle_groom = propose
    return loop


def test_a_draining_loop_s_lanes_do_not_keep_the_groom_silent() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    proposals: list[str] = []

    _loop_after_a_restart(events, proposals).run(max_cycles=1, sleep=lambda _s: None, interval_s=0)

    kinds = [kind for kind, _ in events]
    assert "loop.no_eligible" in kinds
    assert ("backlog.groom_skipped", {"reason": NO_LANE}) not in events
    assert proposals[0] == "3602"  # each further idle lane grooms one more (issue #3673)


def test_replaying_the_morning_of_24_december_gives_a_groom_proposal() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    proposals: list[str] = []
    loop = _loop_after_a_restart(events, proposals)

    loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=0)

    empty = sum(1 for kind, _ in events if kind == "loop.no_eligible")
    groomed = sum(1 for kind, _ in events if kind in {"backlog.groom_skipped", "backlog.split_proposed"})
    assert empty == 3
    assert proposals
    assert groomed + len(proposals) >= empty


def test_a_skip_names_its_true_cause_when_an_engine_is_stopped() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    proposals: list[str] = []
    cause = "an engine stop or a checks pause holds every start"

    def propose(need: object) -> bool:
        proposals.append(str(need))
        return True

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    groom_after_empty_look(MORNING_BOARD, propose, record, lane_free=False, no_lane=cause)

    assert proposals == []
    assert events == [("backlog.groom_skipped", {"reason": cause})]
