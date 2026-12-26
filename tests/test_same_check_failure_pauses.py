"""Local checks failing alike for every issue pause the loop (DEL-R64).

When main is red or the hub's environment is broken, every issue's local
checks fail the same way: the same check (the gate that ran) and the same
failing tests. Each issue in turn would spend its own attempts and end
``stopped``, so the loop pauses instead. The tests here prove the pause
(t-GH-846, DEL-R64) reads the failing check and tests of DEL-R63, waits for
three different issues in a row, names the check and the tests on the pause,
and leaves those attempts uncounted (DEL-R14).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.loop_lanes import wait_for_lanes

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import (
    CHECKS_BROKEN_AFTER,
    CHECKS_BROKEN_RECOVERY_S,
    BoardLoop,
)

if TYPE_CHECKING:
    from collections.abc import Callable


def _issue(number: str) -> BoardIssue:
    """A run-of-the-mill slice on the board, pickable by the loop."""
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=body,
    )


class _Events:
    """Record the events a loop run wrote, for one assertion each."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []

    def on_event(self, event_type: str, payload: dict[str, object]) -> None:
        self.events.append((event_type, payload))


class _LocalChecksFailure(RuntimeError):
    """A delivery that failed the local checks, naming the check and its tests.

    This stands in for a real delivery whose failure names the failing check
    and the failing tests (DEL-R63), the way the loop's contract expects
    (ADR-DEV-012): it reads the check and tests off the exception itself.
    """

    def __init__(self, check: str, tests: list[str]) -> None:
        super().__init__("local_checks_failed")
        self.reason = "local_checks_failed"
        self.failed_check = check
        self.failed_tests = tests


def _failing_loop(*, check: str, tests: list[str]) -> tuple[BoardLoop, _Events, Callable[[], int]]:
    """A loop over several issues whose deliveries always fail the local checks."""
    events = _Events()
    calls = {"n": 0}

    def deliver(_chosen: BoardIssue) -> str:
        calls["n"] += 1
        raise _LocalChecksFailure(check, tests)

    loop = BoardLoop(
        fetch=lambda: [_issue(f"{n}") for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: 0.0,
    )
    return loop, events, lambda: calls["n"]


def test_three_issues_failing_the_same_check_and_tests_pause_the_loop():
    """AC1: three different issues in a row failing alike pause with check and tests named.

    The loop runs :data:`CHECKS_BROKEN_AFTER` deliveries, each on a different
    issue, then writes ``loop.paused`` with the reason ``checks_broken`` and
    the check's and tests' names, and starts nothing further.
    """
    loop, events, calls = _failing_loop(check="uv run pytest -q", tests=["test_price_has_two_decimals"])

    deliveries = loop.run(max_cycles=20, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == CHECKS_BROKEN_AFTER
    assert calls() == CHECKS_BROKEN_AFTER
    paused = [p for kind, p in events.events if kind == "loop.paused"]
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert paused[0]["check"] == "uv run pytest -q"
    assert paused[0]["tests"] == ["test_price_has_two_decimals"]
    assert paused[0]["resumes"] == 0.0 + CHECKS_BROKEN_RECOVERY_S
    picked = [p["external_id"] for kind, p in events.events if kind == "loop.picked"]
    assert len(picked) == CHECKS_BROKEN_AFTER
    assert len(set(picked)) == CHECKS_BROKEN_AFTER  # three different issues, never a fourth


def test_the_paused_attempts_do_not_count_toward_a_stopped_issue():
    """AC2 (DEL-R14): the same-way failures leave issues uncounted, never parked.

    ``local_checks_failed`` is not a retry'd or at-once-parked reason, so the
    issues whose attempts failed the same way are left in ``_started`` with no
    ``loop.parked`` event and no attempt figure named against them — the pause
    holds the queue instead of spending each issue's attempts toward the three
    that label an issue ``stopped``.
    """
    loop, events, calls = _failing_loop(check="uv run pytest -q", tests=["test_same"])

    deliveries = loop.run(max_cycles=10, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == CHECKS_BROKEN_AFTER
    assert calls() == CHECKS_BROKEN_AFTER
    assert len([p for kind, p in events.events if kind == "loop.failed"]) == CHECKS_BROKEN_AFTER
    assert not [p for kind, p in events.events if kind == "loop.parked"]
    assert not [p for kind, p in events.events if kind == "loop.retry"]


def test_different_tests_for_different_issues_do_not_pause_the_loop():
    """AC3: a different failing test on each issue is not the same-way case.

    Each issue fails the local checks on its own *different* test, so nothing
    shows the same check is broken in a row: the loop is not paused and keeps
    picking further issues instead.
    """
    events = _Events()
    tests = iter([["test_a"], ["test_b"], ["test_c"], ["test_d"]])

    def deliver(_chosen: BoardIssue) -> str:
        raise _LocalChecksFailure("uv run pytest -q", next(tests))

    loop = BoardLoop(
        fetch=lambda: [_issue(f"{n}") for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: 0.0,
    )

    deliveries = loop.run(max_cycles=8, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 8  # every issue was tried; none paused the loop
    assert not [p for kind, p in events.events if kind == "loop.paused"]