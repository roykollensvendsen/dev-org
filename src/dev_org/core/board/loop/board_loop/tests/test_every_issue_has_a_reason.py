"""Every open issue the loop reads is picked or named with a reason (issue #1213).

On 16 December issue #1200 was open, labelled ``ready`` and called ready by
``dev-org ready-check``, yet the loop idled with ``loop.no_eligible`` and no
``loop.skipped`` named it. Its last attempts had failed at the prepare step
with no reason code, which keeps an issue in the run's started set; the
started set was dropped from the candidates and from the waiting reasons
alike, so the issue vanished from every event.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from tests.loop_lanes import wait_for_lanes

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import Places
from dev_org.core.board.loop.unpicked_reason import retry_hold_reason, started_reason
from dev_org.model.board.board import BoardIssue, slice_reasons

if TYPE_CHECKING:
    from collections.abc import Callable


def _ready(number: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:1"}),
        has_open_pr=False,
        has_branch=False,
        body=body,
        dependencies={},
    )


class _PrepareRefusedError(RuntimeError):
    """A failure at the prepare step that carries no reason code, like #1200's."""


#: The lanes and places the test loop runs with, fixed so the machine's load
#: never changes a reason (issue #1381).
_LANES = 2
_PLACES = Places(count=_LANES, short="memory", free="fixed by the test")


def _run(
    deliver: Callable[[BoardIssue], str], board: list[BoardIssue], cycles: int = 4
) -> list[tuple[str, dict[str, object]]]:
    """Run the loop with fixed lanes, each look waiting for the lanes the last one started.

    A delivery runs on its own lane thread. On a loaded runner the next look
    could come before that thread finished, and name the issue as still
    running instead of parked (issue #1381); the pause between looks joins it.
    """
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: board,
        deliver=deliver,
        on_event=lambda k, p: events.append((k, p)),
        max_concurrent=_LANES,
        places=lambda: _PLACES,
    )
    loop.run(max_cycles=cycles, sleep=wait_for_lanes, interval_s=60)
    return events


def _skips(events: list[tuple[str, dict[str, object]]], external_id: str) -> list[str]:
    return [str(p["reason"]) for k, p in events if k == "loop.skipped" and p["external_id"] == external_id]


def test_an_issue_that_failed_at_the_prepare_step_is_named_every_look_after() -> None:
    """The failed issue is never left out silently: each later look names it."""
    board = [_ready("1200")]

    def deliver(_chosen: BoardIssue) -> str:
        message = "a leftover folder blocks the prepare step"
        raise _PrepareRefusedError(message)

    events = _run(deliver, board)

    looks = [k for k, _ in events if k == "loop.no_eligible"]
    assert looks, "the loop idled after the failure"
    reasons = _skips(events, "1200")
    assert len(reasons) >= len(looks), f"{len(looks)} looks but only these reasons: {reasons}"
    expected = "parked for this run after 1 failed attempt(s)"
    unmatched = [reason for reason in reasons if expected not in reason]
    assert not unmatched, f"reasons for issue 1200 without {expected!r}: {unmatched}"


def test_every_open_issue_is_picked_or_skipped_each_cycle() -> None:
    """Across a board with a ready, a delivered and a non-ready issue, none goes unnamed."""
    not_ready = dataclasses.replace(_ready("3"), labels=frozenset({"type:delivery", "prio:2"}))
    board = [_ready("1"), _ready("2"), not_ready]

    def deliver(chosen: BoardIssue) -> str:
        # The delivery opens a pull request, which the board shows from then on (issue #5186).
        place = next(n for n, item in enumerate(board) if item.external_id == chosen.external_id)
        board[place] = dataclasses.replace(chosen, has_open_pr=True)
        return f"pr-{chosen.external_id}"

    events = _run(deliver, board, cycles=3)

    picked = {str(p["external_id"]) for k, p in events if k == "loop.picked"}
    for item in board:
        assert item.external_id in picked or _skips(events, item.external_id), item.external_id
    assert any("already delivered in this run" in r for r in _skips(events, "1") + _skips(events, "2"))


def test_ready_check_and_the_loop_agree_on_a_ready_issue() -> None:
    """What ``ready-check`` calls ready, a fresh loop with a free lane picks."""
    board = [_ready("1200")]
    assert slice_reasons(board[0], board) == []  # the verdict ready-check prints as "is ready"

    events = _run(lambda chosen: f"pr-{chosen.external_id}", board, cycles=1)

    assert [p["external_id"] for k, p in events if k == "loop.picked"] == ["1200"]


def test_the_reason_words_for_a_started_or_held_issue() -> None:
    """Each state the loop keeps for an issue has its own words."""
    assert "running" in started_reason(running=True, attempts=None, reasons=[])
    assert "already delivered" in started_reason(running=False, attempts=None, reasons=[])
    parked = started_reason(running=False, attempts=2, reasons=["timeout", "engine_closed"])
    assert parked == "parked for this run after 2 failed attempt(s) (timeout, engine_closed)"
    assert "no reason code" in started_reason(running=False, attempts=1, reasons=[])
    assert retry_hold_reason(5, 3) == "held 2 more look(s) before the retry of a failed attempt"
    assert retry_hold_reason(5, 5) is None
    assert retry_hold_reason(None, 1) is None
