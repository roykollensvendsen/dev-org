"""A red main names its failing test and starts its own mend (issue #4176)."""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.merge.main_watch.main_mend import MEND_EVENT, MEND_TAKEN_EVENT, MainMend
from dev_org.core.merge.main_watch.main_watch import MainRun
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep

if TYPE_CHECKING:
    from collections.abc import Sequence

T0 = dt.datetime(2026, 12, 25, 9, 48, tzinfo=dt.UTC)
LOG = Path(__file__).parent / "fixtures" / "red_main_2026-12-25_1048.log"
TEST = "tests/test_architecture_diagram.py::test_the_committed_layer_diagram_matches_the_code_and_is_linked"


@dataclasses.dataclass
class Issue:
    external_id: str


class StandIn:
    """Main as it stood on 25.12 at 10.48: green, then red on the stale layer diagram."""

    def __init__(self) -> None:
        self.runs = [
            MainRun("g" * 40, T0 - dt.timedelta(minutes=10), green=True),
            MainRun("r" * 40, T0, green=False, failing_tests=("checks",), run_id="51765566659"),
        ]

    def main_runs(self) -> list[MainRun]:
        return self.runs

    def main_run_logs(self, run_id: str) -> list[str]:
        assert run_id == "51765566659"
        return [LOG.read_text()]

    def main_merges(self) -> list[object]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        del mark
        return "900"

    def revert_pr_open(self) -> bool:
        return False

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del number, comment

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []


class Clock:
    def __init__(self, minutes: int) -> None:
        self.at = T0 + dt.timedelta(minutes=minutes)

    def __call__(self) -> dt.datetime:
        return self.at


def _watch(minutes: int, open_prs: list[str] | None = None) -> tuple[MainWatchStep, list[Any], list[Any]]:
    events: list[tuple[str, dict[str, object]]] = []
    starts: list[tuple[str, tuple[str, ...]]] = []

    def start(brief: str, tests: Sequence[str]) -> str:
        starts.append((brief, tuple(tests)))
        return "4200"

    clock = Clock(minutes)
    mend = MainMend(start, lambda: open_prs or [], now=clock)
    gateway: Any = StandIn()
    step = MainWatchStep(gateway, lambda name, payload: events.append((name, payload)), now=clock, mend=mend)
    return step, events, starts


def test_main_red_names_the_failing_test_read_from_the_saved_log_of_25_12() -> None:
    step, events, _ = _watch(0)
    step.look()
    red = [payload for name, payload in events if name == "main.red"]
    assert red[-1]["failing_tests"] == [TEST]


def test_a_main_red_for_five_minutes_starts_one_mend_carrying_the_test_and_its_assertion() -> None:
    step, events, starts = _watch(5)
    step.look()
    step.look()
    assert len(starts) == 1
    brief, tests = starts[0]
    assert tests == (TEST,)
    assert TEST in brief
    assert "the layer diagram is out of date" in brief
    assert (MEND_EVENT, {"issue": "4200", "failing_tests": [TEST]}) in events


def test_no_mend_starts_before_five_minutes_or_when_an_open_pr_names_the_test() -> None:
    early, _, early_starts = _watch(4)
    early.look()
    named, _, named_starts = _watch(6, [f"Fixes {TEST.rsplit('::', maxsplit=1)[-1]}"])
    named.look()
    assert early_starts == []
    assert named_starts == []


def test_the_running_mend_passes_the_red_main_hold_and_only_one_runs() -> None:
    step, _, starts = _watch(5)
    board = [Issue("900"), Issue("4200"), Issue("17")]
    offered = step.guard(lambda: list(board))()
    offered_again = step.guard(lambda: list(board))()
    assert [i.external_id for i in offered] == ["900", "4200"]
    assert [i.external_id for i in offered_again] == ["900", "4200"]
    assert len(starts) == 1


@pytest.mark.parametrize("mark", ["Main is red", "Mend red main"])
def test_an_open_watch_or_mend_issue_naming_the_test_is_taken_and_nothing_is_filed(mark: str) -> None:
    starts: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []

    def start(brief: str, tests: Sequence[str]) -> str:
        del tests
        starts.append(brief)
        return "4411"

    issues = [("4409", f"{mark}: {TEST}")]
    mend = MainMend(start, list, now=lambda: T0 + dt.timedelta(minutes=6), open_issues=lambda: issues)
    mend.look(
        [MainRun("r" * 40, T0, green=False, failing_tests=(TEST,))],
        lambda name, payload: events.append((name, payload)),
    )
    assert starts == []
    assert mend.exempt("4409")
    assert (MEND_TAKEN_EVENT, {"issue": "4409", "failing_tests": [TEST]}) in events
