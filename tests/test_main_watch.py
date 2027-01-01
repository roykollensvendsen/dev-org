"""A red main is caught and mended within the hour (t-GH-1044)."""

from __future__ import annotations

import datetime as dt

from dev_org.core.merge.main_watch.main_watch import (
    ISSUE_LABELS,
    FileIssue,
    MainRun,
    Merge,
    RevertMerge,
    Wait,
    decide,
    suspect,
)

T0 = dt.datetime(2026, 12, 15, 12, 0, tzinfo=dt.UTC)
FAIL = "tests/test_slice_merge.py::test_two_slices_merge"


def _runs() -> list[MainRun]:
    return [
        MainRun("g" * 40, T0, green=True),
        MainRun("r" * 40, T0 + dt.timedelta(minutes=30), green=False, failing_tests=(FAIL,)),
    ]


def _merges() -> list[Merge]:
    return [
        Merge(1, "a" * 40, T0 - dt.timedelta(minutes=5), "before green", ("src/x.py",)),
        Merge(
            2,
            "b" * 40,
            T0 + dt.timedelta(minutes=10),
            "touches slice merge",
            ("src/dev_org/core/generation/build/slice_merge.py",),
        ),
        Merge(3, "c" * 40, T0 + dt.timedelta(minutes=20), "unrelated docs", ("docs/a.md",)),
    ]


def test_a_red_main_files_a_priority_one_issue_naming_test_and_merges() -> None:
    """AC1: a failed run files a prio:1 issue for Claude Code, naming the test and merges."""
    action = decide(_runs(), _merges(), T0 + dt.timedelta(minutes=31), issue_open=False)
    assert isinstance(action, FileIssue)
    assert action.labels == ISSUE_LABELS
    assert "prio:1" in action.labels
    assert "engine:claude-code" in action.labels
    assert FAIL in action.title
    assert FAIL in action.body
    assert "PR #2" in action.body
    assert "PR #3" in action.body
    assert "PR #1" not in action.body  # merged before the last green run


def test_a_green_main_needs_nothing() -> None:
    runs = [*_runs(), MainRun("h" * 40, T0 + dt.timedelta(minutes=40), green=True)]
    assert isinstance(decide(runs, _merges(), T0 + dt.timedelta(hours=3), issue_open=False), Wait)


def test_within_the_hour_the_watch_waits_for_a_fix() -> None:
    action = decide(_runs(), _merges(), T0 + dt.timedelta(minutes=80), issue_open=True)
    assert isinstance(action, Wait)


def test_after_an_hour_the_merge_the_test_points_to_is_reverted() -> None:
    """AC1: still red after an hour, the watch reverts the merge the test points to."""
    action = decide(_runs(), _merges(), T0 + dt.timedelta(minutes=91), issue_open=True)
    assert isinstance(action, RevertMerge)
    assert action.merge.number == 2  # not PR #3, the newer but unrelated merge
    assert "PR #2" in action.reason


def test_an_open_revert_is_not_opened_twice() -> None:
    action = decide(_runs(), _merges(), T0 + dt.timedelta(hours=2), issue_open=True, revert_open=True)
    assert isinstance(action, Wait)


def test_without_a_pointer_no_merge_is_the_suspect() -> None:
    """Issue #3640: a merge the failing tests do not point to is never the suspect."""
    merges = [m for m in _merges() if m.number != 2]
    assert suspect(merges, [FAIL]) is None
    assert suspect([], [FAIL]) is None
