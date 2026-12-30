"""A red older than the fix that closed its issue reopens nothing (issue #5904).

The shape of 30.12: issue #5890 was closed at 00:13 UTC by the merge of its
fix, and at 00:17 UTC the run of a commit from before the fix finished red.
The watch reopened the fixed issue, and a lane was spent on it.
"""

from __future__ import annotations

import datetime as dt

from tests.test_red_main_issue import FAILING, GREEN, MERGE, RED, RepeatGateway

from dev_org.core import main_watch
from dev_org.core.main_watch_step import MainWatchStep
from dev_org.core.red_main_repeat import ClosedIssue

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
