"""A fault in any step of a look never ends the loop (DEL-R47, issue #6056).

Issue #826 proved this for a failed board read, and issue #5551 for the merge
pass, the stall watch and the tmux tick. The groom step had no guard of its
own: a fault in it left the upkeep and was counted as a failed look, named
after the upkeep rather than the groom. These tests make each of the four
steps raise once and check that the loop writes one ``loop.cycle_failed``
naming that step and goes on to the next look, while a ``KeyboardInterrupt``
out of any of them still ends the loop.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests import test_look_fault_keeps_loop as look_fault

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The words every fault in these tests carries.
BOOM = "boom"
#: The four steps of a look this file makes raise, by the stage their record names.
STAGES = ("merge", "stall_watch", "groom", "tmux_tick")


def _waiting_issue(number: str) -> BoardIssue:
    """A ready issue that waits to be split, so the look picks nothing and grooms it."""
    body = "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n## Depends on\n\n- nothing\n"
    labels = frozenset({"ready", "type:delivery", "prio:2", "needs:split"})
    return BoardIssue(external_id=number, title=f"issue {number}", labels=labels, body=body)


class _Run:
    """A loop over a board where nothing can start, so every look grooms; its events and reads."""

    def __init__(self, idle_groom: object = None, **steps: object) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.reads = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=lambda _issue: 0,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            **steps,  # type: ignore[arg-type]
        )
        self.loop.idle_groom = idle_groom  # type: ignore[assignment]  # the caller sets it after building

    def _fetch(self) -> list[BoardIssue]:
        self.reads += 1
        return [_waiting_issue(str(6000 + self.reads))]

    def run(self, looks: int = 2) -> int:
        """Run ``looks`` looks without waiting between them."""
        return self.loop.run(max_cycles=looks, sleep=lambda _s: None, interval_s=0)

    def failed_stages(self) -> list[object]:
        """The stage each ``loop.cycle_failed`` record of the run names."""
        return [payload["stage"] for kind, payload in self.events if kind == "loop.cycle_failed"]


def _raises_once(error: BaseException) -> Callable[..., bool]:
    """A step that raises ``error`` the first time it runs and answers quietly after."""
    calls: list[int] = []

    def step(*_args: object) -> bool:
        calls.append(1)
        if len(calls) == 1:
            raise error
        return False

    return step


def _steps_raising(
    stage: str, error: BaseException, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, object]:
    """The loop's steps, with the one ``stage`` names raising ``error`` on its first run."""
    if stage == "stall_watch":  # the real merge pass of the loop, whose stall watch raises
        return {"merge_pass": look_fault.stall_watch_raising(monkeypatch, tmp_path)}
    wired = {"merge": "merge_pass", "groom": "idle_groom", "tmux_tick": "tmux_tick"}[stage]
    return {wired: _raises_once(error)}


@pytest.mark.parametrize("stage", STAGES)
def test_each_raising_step_of_a_look_writes_one_fault_naming_it_and_the_next_look_comes(
    stage: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC1: one ``loop.cycle_failed`` names the step that raised, and the next look still reads the board."""
    run = _Run(**_steps_raising(stage, KeyError(BOOM), monkeypatch, tmp_path))

    run.run()

    assert run.failed_stages() == [stage]
    assert run.reads == 2


@pytest.mark.parametrize("stage", ["merge", "groom", "tmux_tick"])
def test_an_interrupt_out_of_any_step_of_a_look_still_ends_the_loop(
    stage: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC2: a ``KeyboardInterrupt`` from a step ends the loop with no record, so a stop by hand works."""
    run = _Run(**_steps_raising(stage, KeyboardInterrupt(), monkeypatch, tmp_path))

    with pytest.raises(KeyboardInterrupt):
        run.run(looks=3)

    assert run.failed_stages() == []
    assert run.reads <= 1


def test_a_raising_groom_still_counts_the_look_as_one_that_went_through() -> None:
    """AC3: the groom's fault is its own record, so the look is not written down as a failed one."""
    run = _Run(idle_groom=_raises_once(KeyError(BOOM)))

    run.run()

    failures = [payload for kind, payload in run.events if kind == "loop.cycle_failed"]
    assert [failure["stage"] for failure in failures] == ["groom"]
    assert "in_a_row" not in failures[0]  # a failed look is counted for the backoff; this one is not
