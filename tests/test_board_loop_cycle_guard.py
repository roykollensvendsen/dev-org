"""A failed look at the board is written down, and the loop goes on (issue #826).

A single GitHub hiccup while the loop reads the board (a timeout, a ``gh``
error) used to escape ``BoardLoop.run`` and end the whole loop, which started
the chain of ghost loops and restarts. These tests make the board read fail
and check that the loop keeps running and writes exactly one
``loop.cycle_failed`` per failed look.
"""

from __future__ import annotations

import subprocess

import pytest

from dev_org.cli_shell import CliError
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop, CheckoutStaleError, CheckoutStatus
from dev_org.core.loop_cycle import guarded_cycle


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


def _run_with_first_read_failing(error: Exception) -> tuple[list[tuple[str, dict[str, object]]], list[str]]:
    """Run two looks; the first board read raises ``error``, the second succeeds."""
    events: list[tuple[str, dict[str, object]]] = []
    started: list[str] = []
    reads: list[Exception | list[BoardIssue]] = [error, [_slice("1")]]

    def fetch() -> list[BoardIssue]:
        answer = reads.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def deliver(chosen: BoardIssue) -> int:
        started.append(chosen.external_id)
        return 0

    loop = BoardLoop(
        fetch=fetch,
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    sleeps: list[float] = []
    loop.run(max_cycles=2, sleep=sleeps.append, interval_s=60)
    assert sleeps == [60]  # the failed look still went on to its pause
    return events, started


@pytest.mark.parametrize(
    "error",
    [
        subprocess.TimeoutExpired(cmd=["gh", "issue", "list"], timeout=30),
        CliError("gh issue list failed"),
    ],
    ids=["timeout", "cli_error"],
)
def test_a_failed_board_read_is_written_down_and_the_loop_goes_on(error: Exception) -> None:
    """The board read raising leaves the loop running, with exactly one ``loop.cycle_failed``."""
    events, started = _run_with_first_read_failing(error)

    failures = [payload for kind, payload in events if kind == "loop.cycle_failed"]
    assert len(failures) == 1
    assert failures[0]["stage"] == "select_candidate"
    assert failures[0]["error"]
    assert started == ["1"]  # the next look picked and delivered as usual


def test_a_stale_checkout_raised_in_a_cycle_still_stops_the_loop() -> None:
    """``CheckoutStaleError`` is meant to stop the loop, so the guard lets it through."""
    events: list[tuple[str, dict[str, object]]] = []
    status = CheckoutStatus(head="abc1234", needed="def5678", behind=True)

    def cycle() -> int:
        raise CheckoutStaleError(status)

    with pytest.raises(CheckoutStaleError):
        guarded_cycle(
            cycle, lambda kind, payload: events.append((kind, payload)), passthrough=(CheckoutStaleError,)
        )
    assert events == []
