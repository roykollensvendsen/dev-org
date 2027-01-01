"""A red older than the fix that closed its issue reopens nothing (issue #5904).

The shape of 30.12: issue #5890 was closed at 00:13 UTC by the merge of its
fix, and at 00:17 UTC the run of a commit from before the fix finished red.
The watch reopened the fixed issue, and a lane was spent on it.
"""

from __future__ import annotations

import datetime as dt

from dev_org.adapters.gateway.github.tests.test_red_main_issue import (
    FAILING,
    GREEN,
    MERGE,
    RED,
    RepeatGateway,
)
from dev_org.core.merge.main_watch import main_watch, red_main_repeat
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.core.merge.main_watch.red_main_repeat import ClosedIssue

T0 = dt.datetime(2026, 12, 30, 0, 17, tzinfo=dt.UTC)
CLOSED = T0 - dt.timedelta(minutes=4)
OLD = main_watch.Merge(5880, "3" * 40, CLOSED - dt.timedelta(minutes=30), "feat: old", ())
FIX = main_watch.Merge(5896, "f" * 40, CLOSED - dt.timedelta(seconds=5), "fix: the test", ())


class MergesGateway(RepeatGateway):
    """The repeat fake, with the fix and an older merge on main."""

    def main_merges(self) -> list[main_watch.Merge]:
        return [OLD, FIX]


def _issue() -> ClosedIssue:
    return ClosedIssue("5890", main_watch.issue_for([RED], [MERGE]).body, CLOSED)


def _look(red: main_watch.MainRun) -> tuple[MergesGateway, list[tuple[str, dict[str, object]]]]:
    gateway = MergesGateway([_issue()], [GREEN, red])
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(gateway, lambda name, data: events.append((name, data)), now=lambda: T0)
    step.repeat = gateway
    assert step.look()
    return gateway, events


def test_red_older_than_the_fix_leaves_the_issue_closed() -> None:
    made = OLD.merged + dt.timedelta(seconds=10)
    stale = main_watch.MainRun(OLD.sha, T0, green=False, failing_tests=FAILING, created=made)
    gateway, events = _look(stale)

    assert gateway.reopened == []
    assert gateway.filed == []
    journal = [data for name, data in events if name == "main.red_stale"]
    assert journal == [{"issue": "5890", "sha": OLD.sha, "fix": FIX.sha}]


def test_red_on_the_fix_itself_still_reopens() -> None:
    red = main_watch.MainRun(FIX.sha, T0, green=False, failing_tests=FAILING, created=CLOSED)
    gateway, events = _look(red)

    assert gateway.reopened == ["5890"]
    assert not [name for name, _ in events if name == "main.red_stale"]


def test_red_after_the_fix_still_reopens() -> None:
    red = main_watch.MainRun("9" * 40, T0, green=False, failing_tests=FAILING, created=T0)
    gateway, events = _look(red)

    assert gateway.reopened == ["5890"]
    red_events = [data for name, data in events if name == "main.red"]
    assert red_events[-1]["reopened"] == "5890"


# The shape of 30.12 (issue #5950): issue #5934 closed at a green rerun while its test stayed flaky.
GREEN_AT = RED.finished + dt.timedelta(minutes=20)
GREEN_SHA = "e" * 40


def _green_after(files: tuple[str, ...]) -> tuple[RepeatGateway, list[tuple[str, dict[str, object]]]]:
    """Main red with issue #5934 open, then green on a merge that changed ``files``."""
    gateway = RepeatGateway([], [GREEN, RED, main_watch.MainRun(GREEN_SHA, GREEN_AT, green=True)])
    gateway.issue = "5934"
    gateway.bodies["5934"] = main_watch.issue_for([RED], [MERGE]).body
    gateway.merges = [MERGE, main_watch.Merge(5940, GREEN_SHA, GREEN_AT, "feat: other", files)]
    events: list[tuple[str, dict[str, object]]] = []
    step = MainWatchStep(gateway, lambda name, data: events.append((name, data)), now=lambda: GREEN_AT)
    step.repeat = gateway
    step.red = True
    assert not step.look()
    return gateway, events


def test_green_keeps_the_issue_open_as_flaky_when_its_test_did_not_change() -> None:
    gateway, events = _green_after(("src/dev_org/core/unrelated.py",))

    assert gateway.closed_now == []
    assert gateway.issue == "5934"
    assert red_main_repeat.is_flaky(gateway.bodies["5934"])
    [(number, comment)] = gateway.marked
    assert number == "5934"
    assert "Green alone does not fix" in comment
    assert [data for name, data in events if name == "main.green_flaky"] == [
        {"issue": "5934", "tests": list(FAILING), "sha": GREEN_SHA}
    ]


def test_a_second_green_marks_the_flaky_issue_only_once() -> None:
    gateway, _ = _green_after(("src/dev_org/core/unrelated.py",))
    step = MainWatchStep(gateway, lambda *_: None, now=lambda: GREEN_AT)
    step.repeat = gateway

    assert not step.look()
    assert len(gateway.marked) == 1
    assert gateway.closed_now == []


def test_green_closes_the_issue_when_a_merge_changed_its_test() -> None:
    gateway, events = _green_after((FAILING[0].split("::")[0],))

    assert gateway.closed_now == ["5934"]
    assert gateway.marked == []
    assert not [name for name, _ in events if name == "main.green_flaky"]
