"""A red main never blames a merge that landed after the red run's commit (issue #5360).

On 28.12 main went red on an unstable test; an hour later a merge quarantined
that test, and the watch named the quarantine as the suspect and opened a
revert. A merge after the red commit cannot have caused it.
"""

from __future__ import annotations

import datetime as dt

from tests.test_main_watch_wired import Issue, StandIn

from dev_org.core.merge.main_watch.main_watch import (
    MainRun,
    Merge,
    RevertMerge,
    Wait,
    decide,
    merges_since,
    suspect,
)
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep

T0 = dt.datetime(2026, 12, 28, 2, 0, tzinfo=dt.UTC)
FAIL = "tests/test_unstable.py::test_flaky"
RED_SHA = "d" * 40


def _runs() -> list[MainRun]:
    """Green at T0, then red on the commit of PR #1."""
    return [
        MainRun("g" * 40, T0, green=True),
        MainRun(
            RED_SHA,
            T0 + dt.timedelta(minutes=70),
            green=False,
            failing_tests=(FAIL,),
            created=T0 + dt.timedelta(minutes=63),
        ),
    ]


def _red_merge(files: tuple[str, ...]) -> Merge:
    return Merge(1, RED_SHA, T0 + dt.timedelta(minutes=62), "the red commit", files)


def _quarantine() -> Merge:
    """A merge after the red commit that touches the failing test's file."""
    return Merge(
        2,
        "q" * 40,
        T0 + dt.timedelta(minutes=128),
        "quarantine the unstable test",
        ("tests/test_unstable.py",),
    )


def test_a_later_merge_touching_the_failing_test_is_never_the_suspect() -> None:
    """AC1: only merges up to the red commit are suspects; the later quarantine is not named."""
    merges = [_red_merge(("src/dev_org/unstable.py",)), _quarantine()]
    last_green, red = _runs()[0], _runs()[1]
    cut = merges_since(merges, last_green, red)
    assert [merge.number for merge in cut] == [1]
    assert suspect(cut, (FAIL,)) is not None
    action = decide(_runs(), merges, T0 + dt.timedelta(hours=3), issue_open=True)
    assert isinstance(action, RevertMerge)
    assert action.merge.number == 1


def test_a_later_merge_is_not_named_even_by_time_when_the_red_commit_is_unknown() -> None:
    """AC1: with no merge on the red commit, a merge made after the red run was made is cut off."""
    merges = [_quarantine()]
    cut = merges_since(merges, _runs()[0], _runs()[1])
    assert cut == []


def test_only_a_newer_merge_pointing_at_the_test_opens_no_revert_and_waits() -> None:
    """AC2: the watch opens no revert and waits for a run on the newer commit."""
    merges = [_red_merge(("docs/a.md",)), _quarantine()]
    action = decide(_runs(), merges, T0 + dt.timedelta(hours=3), issue_open=True)
    assert isinstance(action, Wait)
    assert "after the red commit" in action.reason


def test_the_running_watch_opens_no_revert_for_a_merge_after_the_red_commit() -> None:
    """AC2: in the loop's watch step, the quarantine is neither the suspect nor reverted."""
    gateway, events = NightOf28th(), []
    step = MainWatchStep(gateway, lambda e, p: events.append((e, p)), lambda: T0 + dt.timedelta(minutes=71))
    fetch = step.guard(list[Issue])
    fetch()
    step.now = lambda: T0 + dt.timedelta(hours=3)
    fetch()
    assert gateway.issues
    assert gateway.reverts == []
    red = [payload for event, payload in events if event == "main.red"]
    assert red[-1]["suspect"] is None


class NightOf28th(StandIn):
    """The stand-in on the night of 28.12: red on a docs merge, then the quarantine."""

    def __init__(self) -> None:
        super().__init__()
        self.runs = _runs()

    def main_merges(self) -> list[Merge]:
        return [_red_merge(("docs/a.md",)), _quarantine()]
