"""Looks that keep failing slow the loop down and are reported, never ending it (issue #827).

Once a failed look no longer ends the loop (issue #826), a lasting fault such
as GitHub being down would fail a look every pause for hours. These tests make
the board read fail many times in a row and check the pause doubles up to its
cap, that ``loop.unhealthy`` is written once after the threshold, and that the
loop keeps running.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.loop_cycle import MAX_FAILURE_PAUSE_S, UNHEALTHY_AFTER, CycleBackoff
from dev_org.entries.cli.cli_shell import CliError

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue


def _run_failing(
    failures: int, *, then_ok: int = 0, interval_s: float = 60
) -> tuple[list[tuple[str, dict[str, object]]], list[float]]:
    """Run the loop with ``failures`` failing board reads, then ``then_ok`` empty reads."""
    events: list[tuple[str, dict[str, object]]] = []
    reads = [False] * failures + [True] * then_ok

    def fetch() -> list[BoardIssue]:
        if reads and not reads.pop(0):
            msg = "gh: could not connect to api.github.com"
            raise CliError(msg)
        return []

    loop = BoardLoop(
        fetch=fetch,
        deliver=lambda _chosen: 0,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    sleeps: list[float] = []
    loop.run(max_cycles=failures + then_ok + 1, sleep=sleeps.append, interval_s=interval_s)
    return events, sleeps


def test_repeated_failed_looks_double_the_pause_up_to_ten_minutes() -> None:
    """The first failure keeps the pause; each further one doubles it, capped at 10 minutes."""
    events, sleeps = _run_failing(7)
    assert sleeps[:7] == [60, 120, 240, 480, 600, 600, 600]
    failed = [payload for kind, payload in events if kind == "loop.cycle_failed"]
    assert [p["in_a_row"] for p in failed] == [1, 2, 3, 4, 5, 6, 7]
    assert [p["pause_s"] for p in failed] == sleeps[:7]


def test_a_look_that_works_resets_the_pause() -> None:
    """After a look that does not fail, the loop pauses its ordinary interval again."""
    _events, sleeps = _run_failing(3, then_ok=2)
    assert sleeps[:5] == [60, 120, 240, 60, 60]


def test_many_failed_looks_in_a_row_write_loop_unhealthy_once_and_the_loop_goes_on() -> None:
    """The 30th failure in a row writes ``loop.unhealthy`` once; the loop keeps looking."""
    events, sleeps = _run_failing(UNHEALTHY_AFTER + 5, then_ok=1)
    unhealthy = [payload for kind, payload in events if kind == "loop.unhealthy"]
    assert len(unhealthy) == 1
    assert unhealthy[0]["in_a_row"] == UNHEALTHY_AFTER
    datetime.fromisoformat(str(unhealthy[0]["since_at"]))
    kinds = [kind for kind, _payload in events]
    position = kinds.index("loop.unhealthy")
    assert kinds[position - 1] == "loop.cycle_failed"  # written after the failure it counts
    # The loop never exited: every bounded look ran and paused.
    assert len(sleeps) == UNHEALTHY_AFTER + 6
    assert max(sleeps) == MAX_FAILURE_PAUSE_S


def test_the_backoff_names_when_the_failures_began() -> None:
    """``since_at`` is the time of the first failure in the row, in UTC."""
    events: list[tuple[str, dict[str, object]]] = []
    start = datetime(2026, 12, 16, 3, 0, tzinfo=UTC)
    backoff = CycleBackoff(
        lambda kind, payload: events.append((kind, payload)), 60, unhealthy_after=2, clock=lambda: start
    )

    def failing() -> int:
        msg = "board read timed out"
        raise TimeoutError(msg)

    backoff.run(failing)
    backoff.run(failing)
    assert ("loop.unhealthy", {"in_a_row": 2, "since_at": "2026-12-16T03:00:00+00:00"}) in events


def test_an_interval_longer_than_the_cap_is_never_shortened() -> None:
    """A loop asked to pause longer than the cap keeps its own pause while failing."""
    backoff = CycleBackoff(lambda _kind, _payload: None, 900)

    def failing() -> int:
        msg = "board read timed out"
        raise TimeoutError(msg)

    for _ in range(4):
        backoff.run(failing)
    assert backoff.pause_s == 900
