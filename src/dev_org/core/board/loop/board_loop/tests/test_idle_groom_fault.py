"""A fault in the idle grooming round leaves the loop picking work (DEL-R47, issue #6654).

When a look starts nothing, the upkeep grooms the backlog on the idle lanes.
Issue #6056 guarded that round; this file proves the whole path: the groom
raising is one ``loop.cycle_failed`` named ``groom``, and the next look still
picks a ready issue and starts its delivery.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from dev_org.model.backlog.backlog_groom import GroomNeed

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


def _issue(number: str, *labels: str) -> BoardIssue:
    """A ready delivery issue with the extra ``labels``."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2", *labels}),
        body=BODY,
    )


class _Run:
    """A loop whose first look sees only an issue to split, and whose later looks see a ready one."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.started: list[str] = []
        self.grooms = 0
        self.reads = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=self._deliver,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
        )
        self.loop.idle_groom = self._groom

    def _fetch(self) -> list[BoardIssue]:
        self.reads += 1
        if self.reads == 1:
            return [_issue("6601", "needs:split")]
        return [_issue("6602")]

    def _deliver(self, chosen: BoardIssue) -> int:
        self.started.append(chosen.external_id)
        return 0

    def _groom(self, _need: GroomNeed) -> bool:
        self.grooms += 1
        # Not a failed proposal, which the round journals itself, but a fault it did not expect.
        message = "the groom broke"
        raise KeyError(message)

    def failed_stages(self) -> list[object]:
        """The stage each ``loop.cycle_failed`` record names."""
        return [payload["stage"] for kind, payload in self.events if kind == "loop.cycle_failed"]


def test_a_raising_groom_is_one_fault_named_groom_and_the_next_look_comes() -> None:
    """AC1: the groom raising during a look writes ``loop.cycle_failed`` for ``groom``, and the loop looks again."""
    run = _Run()

    run.loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)

    assert run.grooms >= 1
    assert run.failed_stages() == ["groom"]
    assert run.reads == 2


def test_after_a_raising_groom_the_next_look_starts_the_ready_issue() -> None:
    """AC2: the look after the groom fault still picks the ready issue and starts its delivery."""
    run = _Run()

    run.loop.run(max_cycles=2, sleep=lambda _s: None, interval_s=0)

    assert run.grooms >= 1
    assert run.started == ["6602"]
