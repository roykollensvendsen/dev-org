"""A fault in one step of a look never ends the loop (DEL-R47, issue #5551).

The fetch and the pick were already guarded (epic #643). A look also runs the
merge pass, the stall watch inside it, the quiet watch and the tmux tick.
These tests make each raise in one look and check that the loop writes one
``loop.cycle_failed`` naming that stage and goes on to the next look, while a
``KeyboardInterrupt`` still ends the loop so the operator can stop it.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import LANE_PREFIX

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate import stale_review
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass, stall_facts

#: The words every fault in these tests carries.
BOOM = "boom"
#: How long a look waits for the last delivery's lane before reading the board anyway.
WAIT_DEADLINE_S = 10.0

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

Events = list[tuple[str, dict[str, object]]]


def _slice(number: str) -> BoardIssue:
    """One ready slice the loop may pick."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"Issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=body,
    )


def _first_call_raises(error: BaseException) -> Callable[[], str]:
    """A step that raises ``error`` the first time it runs and answers after."""
    calls: list[int] = []

    def step() -> str:
        calls.append(1)
        if len(calls) == 1:
            raise error
        return "nothing to merge"

    return step


def _no_lane_running() -> bool:
    """True when no delivery lane thread of the loop is still alive."""
    lanes = [thread for thread in threading.enumerate() if thread.name.startswith(LANE_PREFIX)]
    return not any(thread.is_alive() for thread in lanes)


def _wait_until(condition: Callable[[], bool], deadline_s: float = WAIT_DEADLINE_S) -> None:
    """Poll ``condition`` until it holds or ``deadline_s`` has passed."""
    deadline = time.monotonic() + deadline_s
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)


class _Run:
    """A loop over a board that gains one issue per look, its events and its board reads."""

    def __init__(self, **steps: object) -> None:
        self.events: Events = []
        self.reads = 0
        self.loop = BoardLoop(
            fetch=self._fetch,
            deliver=lambda _issue: 0,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            **steps,  # type: ignore[arg-type]
        )

    def _fetch(self) -> list[BoardIssue]:
        # The next look waits for the last delivery's lane to end, or it reads that issue's
        # file as still in flight and starts nothing (issues #5818, #5824).
        _wait_until(_no_lane_running)
        self.reads += 1
        return [_slice(str(self.reads))]

    def run(self, looks: int = 2) -> int:
        """Run ``looks`` looks without waiting between them."""
        return self.loop.run(max_cycles=looks, sleep=lambda _s: None, interval_s=0)

    def failures(self) -> list[dict[str, object]]:
        """The ``loop.cycle_failed`` records the run wrote."""
        return [payload for kind, payload in self.events if kind == "loop.cycle_failed"]


def _assert_one_fault_and_next_look(run: _Run, stage: str) -> None:
    """One ``loop.cycle_failed`` names ``stage``, and both looks read the board and started work."""
    failures = run.failures()
    assert [failure["stage"] for failure in failures] == [stage]
    assert failures[0]["error"] == "boom"
    assert run.reads == 2  # the next look came


def test_a_raising_merge_pass_writes_one_fault_named_merge_and_the_next_look_comes() -> None:
    """AC1: the merge pass raising in one look is one ``loop.cycle_failed`` with the stage ``merge``."""
    run = _Run(merge_pass=_first_call_raises(RuntimeError(BOOM)))

    started = run.run()

    _assert_one_fault_and_next_look(run, "merge")
    assert started == 2  # each look still picked and delivered


def test_a_raising_tmux_tick_writes_one_fault_named_tmux_tick_and_the_next_look_comes() -> None:
    """AC2: the look's tmux tick raising is one ``loop.cycle_failed`` with the stage ``tmux_tick``."""
    calls: list[int] = []

    def tick() -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError(BOOM)

    run = _Run(tmux_tick=tick)

    started = run.run()

    _assert_one_fault_and_next_look(run, "tmux_tick")
    assert started == 2


def test_a_raising_quiet_watch_writes_one_fault_named_quiet_watch_and_the_look_still_picks() -> None:
    """AC2: the look's watch for silent deliveries raising never skips the pick of that look."""
    run = _Run()
    calls: list[int] = []

    def look(_issues: object, _emit: object) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError(BOOM)

    run.loop.quiet_watch = SimpleNamespace(look=look)  # type: ignore[assignment]

    started = run.run()

    _assert_one_fault_and_next_look(run, "quiet_watch")
    assert started == 2  # the first look picked despite the fault


class _Door:
    """The merge door the pass opens, with a service that is never reached."""

    def adapter(self, _repo: str) -> object:
        return object()

    def service(self, _adapter: object, _store: object, **_kwargs: object) -> object:
        return SimpleNamespace(run_once=lambda _snapshots: None, on_event=lambda _kind, _payload: None)


def stall_watch_raising(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], str]:
    """The real merge pass of the loop, whose stall watch reading raises ``boom``."""

    def raising(_snapshots: object, _adapter: object) -> list[dict[str, object]]:
        raise RuntimeError(BOOM)

    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "loop_merge_front", lambda _gateway: _Door())
    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: lambda _kind, _payload: None)
    monkeypatch.setattr(merge_pass, "MergeStateStore", object)
    monkeypatch.setattr(merge_pass, "loop_merge_snapshots", lambda _adapter, _verdicts=None: [])
    monkeypatch.setattr(merge_pass, "keep_gone_pulls", lambda *_args: None)
    monkeypatch.setattr(stale_review, "ask_again", lambda snapshots, *_args: snapshots)
    monkeypatch.setattr(stall_facts, "with_stall_facts", raising)
    built = merge_pass.loop_merge_pass("example/shop", gateway_type=object, delivery_running=lambda _n: False)  # type: ignore[arg-type]
    return _first_call_raises_with(built)


def _first_call_raises_with(built: Callable[[], str]) -> Callable[[], str]:
    """The built pass on the first call, a quiet answer after."""
    calls: list[int] = []

    def step() -> str:
        calls.append(1)
        return built() if len(calls) == 1 else "nothing to merge"

    return step


def test_a_raising_stall_watch_writes_one_fault_named_stall_watch_and_the_next_look_comes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC2: the stall watch raising inside the merge pass is named ``stall_watch``, not ``merge``."""
    run = _Run(merge_pass=stall_watch_raising(monkeypatch, tmp_path))

    started = run.run()

    _assert_one_fault_and_next_look(run, "stall_watch")
    assert started == 2
    assert ("loop.merge_failed", {"error": "boom"}) in run.events  # the repeat guard still sees it


@pytest.mark.parametrize("step", ["merge_pass", "tmux_tick"])
def test_an_interrupt_raised_in_a_look_still_ends_the_loop(step: str) -> None:
    """AC3: a ``KeyboardInterrupt`` out of a step of a look ends the loop, so the operator can stop it."""
    run = _Run(**{step: _first_call_raises(KeyboardInterrupt())})

    with pytest.raises(KeyboardInterrupt):
        run.run(looks=3)

    assert run.failures() == []
    assert run.reads <= 1  # no further look came
