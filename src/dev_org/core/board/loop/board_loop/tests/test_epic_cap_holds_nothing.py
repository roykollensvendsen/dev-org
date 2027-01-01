"""An epic's cap of eight open children holds no child back (issue #6354).

BOARD-R34 sets the cap only as a first guess, so an epic's list fits on a
phone; dev-org holds no child back because of it. These tests give an epic
nine open, ready children and show that one look picks the ninth like any
other ready slice, that no skip reason names the epic or its count, and
that the epic's progress block still says it is over the cap.
"""

from __future__ import annotations

from datetime import UTC, datetime

from tests.loop_lanes import wait_for_lanes

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.limits import Places
from dev_org.core.plan.spec.epic import CAP, Child, render_progress_block
from dev_org.model.board.board import BoardIssue

#: The epic the children name on their first line.
_EPIC = "4283"

#: One more child than the cap, so the ninth stands above it.
_CHILDREN = [str(6400 + place) for place in range(CAP + 1)]

#: A lane for every child, so one look can start them all.
_LANES = len(_CHILDREN)
_PLACES = Places(count=_LANES, short="memory", free="fixed by the test")


def _child(number: str) -> BoardIssue:
    body = (
        f"Part of epic #{_EPIC}\n\n## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/x{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"child {number}",
        labels=frozenset({"ready", "type:delivery", "prio:1"}),
        has_open_pr=False,
        has_branch=False,
        body=body,
        dependencies={},
    )


def _epic() -> BoardIssue:
    return BoardIssue(
        external_id=_EPIC,
        title="the epic",
        labels=frozenset({"type:epic"}),
        has_open_pr=False,
        has_branch=False,
        body="## Why\n\nA plan of slices.\n",
        dependencies={},
    )


def _one_look() -> list[tuple[str, dict[str, object]]]:
    """Run one look of the loop over the epic and its nine children."""
    board = [_epic(), *(_child(number) for number in _CHILDREN)]
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: board,
        deliver=lambda chosen: f"pr-{chosen.external_id}",
        on_event=lambda kind, payload: events.append((kind, payload)),
        max_concurrent=_LANES,
        places=lambda: _PLACES,
    )
    loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)
    wait_for_lanes()
    return events


def _names_the_cap(reason: str) -> bool:
    words = reason.lower()
    return _EPIC in reason or "epic" in words or f"{CAP}" in reason or "cap" in words


def test_one_look_picks_the_ninth_child_like_any_other() -> None:
    """With a lane for each, one look picks all nine children, the ninth among them."""
    events = _one_look()

    picked = sorted(str(payload["external_id"]) for kind, payload in events if kind == "loop.picked")
    assert picked == sorted(_CHILDREN)
    assert _CHILDREN[-1] in picked


def test_no_skip_reason_names_the_epic_or_its_count() -> None:
    """No child is skipped, and only the epic itself waits, for being an epic."""
    events = _one_look()

    skips = [(str(p["external_id"]), str(p["reason"])) for kind, p in events if kind == "loop.skipped"]
    assert not [skip for skip in skips if skip[0] in _CHILDREN]
    held_by_cap = [skip for skip in skips if skip[0] != _EPIC and _names_the_cap(skip[1])]
    assert not held_by_cap


def test_the_progress_block_still_says_over_the_cap() -> None:
    """The cap stays visible on the epic's board without holding any work."""
    children = [Child(issue=int(number), title=f"child {number}", done=False) for number in _CHILDREN]

    block = render_progress_block(
        children, when=datetime(2026, 12, 31, 12, 0, tzinfo=UTC), change="#6408 was added."
    )

    assert f"{CAP + 1} open, over the cap of {CAP}." in block
    assert f"- [ ] #{_CHILDREN[-1]} child {_CHILDREN[-1]}" in block
