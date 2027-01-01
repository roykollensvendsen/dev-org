"""Lanes keep working while main is red from a known test, within two bounds (issue #4492).

On 23 December main was red for an hour from a test no pull request had
touched, and the loop held all new work, so the lanes stood idle.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from dev_org.core.merge.main_watch.main_watch import TITLE_MARK, MainRun
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.core.merge.main_watch.red_main_bound import (
    LANES_FULL,
    RED_TOO_LONG,
    UNKNOWN,
    LaneRoom,
    waiting_for_main,
)
from dev_org.model.results.red_runs import waits_for_main_lines

T0 = dt.datetime(2026, 12, 23, 9, 56, tzinfo=dt.UTC)
TEST = "tests/test_flow.py::test_a_test_no_pull_request_touched"
LOG = f"2026-12-23T09:58:00Z FAILED {TEST} - AssertionError: boom"


@dataclass
class Issue:
    external_id: str


class Gateway:
    """A host whose main turned red at ``T0``; the logs name the failing test unless told not to."""

    def __init__(self, *, logs: list[str] | None = None) -> None:
        self.logs = [LOG] if logs is None else logs

    def main_runs(self) -> list[MainRun]:
        green = MainRun("g" * 40, T0 - dt.timedelta(minutes=10), green=True)
        red = MainRun("r" * 40, T0, green=False, failing_tests=("checks",), run_id="7")
        return [green, red]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return self.logs

    def main_merges(self) -> list[object]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        return "900" if mark == TITLE_MARK else None

    def revert_pr_open(self) -> bool:
        return False


BOARD = [Issue("900"), Issue("GH-1"), Issue("GH-2")]


def _look(
    *,
    waiting: int,
    lanes: int = 2,
    after: dt.timedelta = dt.timedelta(minutes=30),
    logs: list[str] | None = None,
) -> tuple[list[Issue], dict[str, object]]:
    """One guarded board read on a red main; the issues offered and the ``main.red`` payload."""
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(
        Gateway(logs=logs),  # type: ignore[arg-type]
        lambda name, payload: events.append((name, payload)),
        now=lambda: T0 + after,
        room=LaneRoom(lanes, lambda: waiting),
    )
    offered = step.guard(lambda: list(BOARD))()
    return offered, next(payload for name, payload in events if name == "main.red")


def test_lanes_keep_taking_issues_while_main_is_red_from_a_known_test() -> None:
    offered, red = _look(waiting=1)
    assert offered == BOARD
    assert red["held"] is False
    assert red["bound"] is None
    assert red["failing_tests"] == [TEST]


def test_a_red_main_whose_failing_test_is_unknown_still_holds_new_work() -> None:
    offered, red = _look(waiting=0, logs=[])
    assert offered == [Issue("900")]
    assert red["bound"] == UNKNOWN


def test_both_bounds_hold_new_work_and_the_trace_names_the_one_that_held() -> None:
    # As many pull requests wait for main as there are lanes.
    offered, red = _look(waiting=2, lanes=2)
    assert offered == [Issue("900")]
    assert (red["held"], red["bound"]) == (True, LANES_FULL)
    # One waiting pull request fewer lets the lanes work again.
    assert _look(waiting=1, lanes=2)[0] == BOARD
    # Main red for over two hours starts no new work, even with lanes free.
    offered, red = _look(waiting=0, after=dt.timedelta(hours=2, minutes=1))
    assert offered == [Issue("900")]
    assert (red["held"], red["bound"]) == (True, RED_TOO_LONG)
    assert _look(waiting=0, after=dt.timedelta(hours=2))[0] == BOARD


def test_the_waiting_pull_requests_are_counted_from_their_note() -> None:
    note = "\n".join(waits_for_main_lines({"red_on_main": [TEST]}))
    prs: list[dict[str, object]] = [
        {"body": f"## Intent\n{note}"},
        {"body": "Nothing about main"},
        {"body": None},
    ]
    assert waiting_for_main(prs) == 1


def test_the_lanes_fill_up_as_pull_requests_start_waiting_for_main() -> None:
    # The waiting count is read again on every look, so the bound follows it.
    counts = iter([1, 2])
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(
        Gateway(),  # type: ignore[arg-type]
        lambda name, payload: events.append((name, payload)),
        now=lambda: T0 + dt.timedelta(minutes=30),
        room=LaneRoom(2, lambda: next(counts)),
    )
    fetch = step.guard(lambda: list(BOARD))
    assert fetch() == BOARD
    assert fetch() == [Issue("900")]
    bounds = [payload["bound"] for name, payload in events if name == "main.red"]
    assert bounds == [None, LANES_FULL]


def test_a_loop_without_lane_room_still_holds_all_new_work_on_a_red_main() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(
        Gateway(),  # type: ignore[arg-type]
        lambda name, payload: events.append((name, payload)),
        now=lambda: T0 + dt.timedelta(minutes=30),
    )
    assert step.guard(lambda: list(BOARD))() == [Issue("900")]
    red = next(payload for name, payload in events if name == "main.red")
    assert (red["held"], red["bound"]) == (True, UNKNOWN)
