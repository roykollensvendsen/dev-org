"""A ready issue waits while a live session outside the loop claims it (BOARD-R48, issue #6652).

The loop reads the claim files a person's ``dev-org deliver`` takes, through
the same reader ``dev-org work`` hands it. A live claim holds its issue and
the skip names it; once the claim's process is gone the issue is picked; a
claim file that cannot be read holds its issue, as an unreadable dependency
does (issue #831).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.loop_lanes import then

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/shop/part_{n}.py\n\n## Depends on\n\n- nothing\n"
)
_OUTSIDE_PID = 424242


def _issue(number: str, prio: str = "prio:1") -> BoardIssue:
    """A ready slice with a file of its own."""
    labels = frozenset({"ready", "type:delivery", prio})
    return BoardIssue(external_id=number, title=f"Task {number}", labels=labels, body=_BODY.format(n=number))


class _Look:
    """A loop over ``issues`` whose held issues are the outside claims in ``folder``."""

    def __init__(self, folder: Path, issues: list[BoardIssue]) -> None:
        """No process alive yet, nothing started, nothing sent."""
        self.live: set[int] = set()
        self.started: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(
            fetch=lambda: list(issues),
            deliver=self._deliver,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            held_issues=lambda: attempt_claim.outside_holders(
                folder, own_pid=1, alive=self.live.__contains__
            ),
        )

    def _deliver(self, chosen: BoardIssue) -> str:
        """Note the start and name a pull request."""
        self.started.append(chosen.external_id)
        return f"PR-{chosen.external_id}"

    def once(self) -> None:
        """One look at the board."""
        self.loop.run(max_cycles=1, sleep=then(lambda _s: None), interval_s=60)

    def skip_reasons(self, number: str) -> list[str]:
        """Every ``loop.skipped`` reason sent for ``number``."""
        skips = [payload for kind, payload in self.events if kind == "loop.skipped"]
        return [str(payload["reason"]) for payload in skips if payload["external_id"] == number]


def test_a_live_outside_claim_holds_the_issue_and_the_skip_names_it(tmp_path: Path) -> None:
    """The claimed issue is not picked; its skip names the claim's attempt and process."""
    attempt_claim.take(tmp_path, external_id="GH-1", attempt_id="a-hand-1", pid=_OUTSIDE_PID)
    look = _Look(tmp_path, [_issue("1"), _issue("2", "prio:2")])
    look.live.add(_OUTSIDE_PID)

    look.once()

    assert look.started == ["2"]
    assert any("a-hand-1" in why and f"process {_OUTSIDE_PID}" in why for why in look.skip_reasons("1"))


def test_the_issue_is_picked_at_the_next_look_once_the_claim_is_gone(tmp_path: Path) -> None:
    """While the claim's process lives nothing starts; once it ends the same issue is picked."""
    claim = attempt_claim.take(tmp_path, external_id="GH-1", attempt_id="a-hand-1", pid=_OUTSIDE_PID)
    look = _Look(tmp_path, [_issue("1")])
    look.live.add(_OUTSIDE_PID)

    look.once()
    assert look.started == []

    look.live.clear()
    attempt_claim.release(claim)
    look.once()

    assert look.started == ["1"]


def test_an_unreadable_claim_holds_its_issue(tmp_path: Path) -> None:
    """A claim file that cannot be read keeps its issue waiting, with the claim named."""
    (tmp_path / "GH-1.json").write_text("{torn", encoding="utf-8")
    look = _Look(tmp_path, [_issue("1"), _issue("2", "prio:2")])

    look.once()

    assert look.started == ["2"]
    assert any("GH-1.json could not be read" in why for why in look.skip_reasons("1"))
