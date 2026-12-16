"""Failed looks in a row slow the loop down and are reported, never ending it (issue #827).

A lasting fault (GitHub down, a lost token) used to make the loop fail its
look every minute for hours. These tests make every board read fail and
check that the pause doubles up to a cap, that the 30th failure in a row
writes ``loop.unhealthy`` once, and that the loop still does not exit.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.cli_shell import CliError
from dev_org.core.board_loop import BoardLoop
from dev_org.core.cycle_backoff import MAX_PAUSE_S, UNHEALTHY_AFTER, CycleBackoff
from dev_org.core.log_catalogue import EVENT_CATALOGUE

if TYPE_CHECKING:
    from dev_org.core.board import BoardIssue


def _failing_loop(events: list[tuple[str, dict[str, object]]], reads: list[object]) -> BoardLoop:
    """A loop whose board reads answer from ``reads``, raising each exception in it."""

    def fetch() -> list[BoardIssue]:
        answer = reads.pop(0) if reads else CliError("gh issue list failed")
        if isinstance(answer, Exception):
            raise answer
        return []

    return BoardLoop(
        fetch=fetch,
        deliver=lambda _chosen: 0,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def test_repeated_failed_looks_double_the_pause_up_to_ten_minutes() -> None:
    """Each failed look in a row doubles the pause, capped at 10 minutes, and the events name it."""
    events: list[tuple[str, dict[str, object]]] = []
    loop = _failing_loop(events, [])
    sleeps: list[float] = []
    loop.run(max_cycles=8, sleep=sleeps.append, interval_s=60)
    assert sleeps == [60, 120, 240, 480, 600, 600, 600]
    failures = [payload for kind, payload in events if kind == "loop.cycle_failed"]
    assert [p["in_a_row"] for p in failures] == list(range(1, 9))
    assert [p["pause_s"] for p in failures][:5] == [60, 120, 240, 480, 600]
    assert MAX_PAUSE_S == 600


def test_a_successful_look_resets_the_pause() -> None:
    """After a look succeeds, the next failure starts again from the normal pause."""
    events: list[tuple[str, dict[str, object]]] = []
    fail = CliError("gh issue list failed")
    loop = _failing_loop(events, [fail, fail, fail, [], fail])
    sleeps: list[float] = []
    loop.run(max_cycles=5, sleep=sleeps.append, interval_s=60)
    assert sleeps == [60, 120, 240, 60]


def test_thirty_failed_looks_in_a_row_report_the_loop_unhealthy_without_exiting() -> None:
    """The 30th failure in a row writes one ``loop.unhealthy``; the loop runs every bounded look."""
    events: list[tuple[str, dict[str, object]]] = []
    loop = _failing_loop(events, [])
    sleeps: list[float] = []
    loop.run(max_cycles=UNHEALTHY_AFTER + 5, sleep=sleeps.append, interval_s=60)
    assert len(sleeps) == UNHEALTHY_AFTER + 4  # never exited early
    unhealthy = [payload for kind, payload in events if kind == "loop.unhealthy"]
    assert len(unhealthy) == 1
    assert unhealthy[0]["in_a_row"] == UNHEALTHY_AFTER
    assert isinstance(unhealthy[0]["since_at"], str)
    assert not any(kind == "loop.stopping" for kind, _ in events)
    assert UNHEALTHY_AFTER == 30


def test_unhealthy_names_when_the_run_of_failures_began() -> None:
    """``since_at`` is the time of the first failure in the run, in UTC."""
    events: list[tuple[str, dict[str, object]]] = []
    times = iter([datetime(2026, 12, 16, 3, 0, tzinfo=UTC), datetime(2026, 12, 16, 4, 0, tzinfo=UTC)])
    backoff = CycleBackoff(
        60, lambda kind, payload: events.append((kind, payload)), unhealthy_after=2, now=lambda: next(times)
    )

    def failing() -> int:
        message = "down"
        raise CliError(message)

    backoff.run(failing)
    backoff.run(failing)
    assert events[-1] == ("loop.unhealthy", {"in_a_row": 2, "since_at": "2026-12-16T03:00:00Z"})


def test_the_catalogue_lists_the_backoff_fields_and_the_unhealthy_event() -> None:
    """The log page's built table carries the new fields and ``loop.unhealthy``."""
    required = EVENT_CATALOGUE["loop.cycle_failed"]["required_payload"]
    assert isinstance(required, list)
    assert {"in_a_row", "pause_s"} <= set(required)
    assert EVENT_CATALOGUE["loop.unhealthy"]["required_payload"] == ["in_a_row", "since_at"]
