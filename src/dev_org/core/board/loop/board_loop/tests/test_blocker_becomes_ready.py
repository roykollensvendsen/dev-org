"""Issue #3606: an issue that ready issues wait on becomes ready by itself.

On 24 December seven ready issues waited for issue #3325 to merge, but
issue #3325 had no ``ready`` label, so no lane could take it and the loop
picked nothing for twenty minutes without saying why.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.model.backlog.backlog_groom import groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.waiting_blockers import no_eligible_payload, waiting_on

if TYPE_CHECKING:
    from dev_org.model.backlog.backlog_groom import GroomNeed

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/{n}.py\n\n## Depends on\n\n{depends}\n"
)
Events = list[tuple[str, dict[str, object]]]


def issue(number: str, *labels: str, depends: str = "") -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", *labels}),
        body=BODY.format(n=number, depends=f"- #{depends}" if depends else "- nothing"),
        dependencies={depends: "open"} if depends else {},
    )


def waiters_and_blocker(*blocker_labels: str) -> list[BoardIssue]:
    """Three ready issues that wait for issue #10, which has no ``ready`` label."""
    return [
        issue("11", "ready", depends="10"),
        issue("12", "ready", depends="10"),
        issue("13", "ready", depends="10"),
        issue("10", *blocker_labels),
    ]


class Labeller:
    """The idle groom step: proposes nothing, and labels what the core hands ``apply``."""

    def __init__(self, board: list[BoardIssue]) -> None:
        self.board = board
        self.proposed: list[GroomNeed] = []

    def __call__(self, need: GroomNeed) -> bool:
        self.proposed.append(need)
        return True

    def apply(self, need: GroomNeed) -> bool:
        assert need.kind == "ready"
        index = next(i for i, found in enumerate(self.board) if found.external_id == need.issue.external_id)
        self.board[index] = replace(need.issue, labels=need.issue.labels | {"ready"})
        return True


def test_three_waiters_get_their_blocker_labelled_ready_and_named() -> None:
    board = waiters_and_blocker()
    step = Labeller(board)
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda chosen: chosen.external_id,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.idle_groom = GroomStep(step, apply=step.apply)
    loop.run(max_cycles=1, sleep=lambda _s: None, interval_s=60)

    idle = [payload for kind, payload in events if kind == "loop.no_eligible"]
    assert idle[0]["blockers"] == [{"external_id": "10", "waiting": 3}]
    made_ready = {"external_id": "10", "title": "issue 10", "ready_check": "passed", "failing_reasons": []}
    assert ("backlog.blocker_ready", made_ready) in events
    assert step.proposed == []
    assert "ready" in next(found for found in board if found.external_id == "10").labels


def test_a_blocker_that_lacks_a_section_gets_it_proposed() -> None:
    board = waiters_and_blocker()
    blocker = board[-1]
    board[-1] = replace(blocker, body=blocker.body.replace("## Why\n\nNeeded.\n\n", ""))

    needs = groom_needs(board)

    assert [(need.issue.external_id, need.kind, need.sections) for need in needs] == [
        ("10", "groom", ("Why",))
    ]


def test_a_blocker_left_to_a_person_is_named_but_never_labelled() -> None:
    board = waiters_and_blocker("needs:human")

    assert groom_needs(board) == []
    assert no_eligible_payload(board)["blockers"] == [{"external_id": "10", "waiting": 3}]


def test_a_ready_dependency_is_no_blocker() -> None:
    board = waiters_and_blocker("ready")

    assert waiting_on(board) == {}
