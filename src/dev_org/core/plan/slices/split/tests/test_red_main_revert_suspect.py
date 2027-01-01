"""A red-main revert hits only a merge that touched the failure (issue #3640).

On 24 December the view-time guard failed because new view tests had no
recorded time, and the watch reverted PR #3375, which changed CI's workflow
and a script but no view test.
"""

from __future__ import annotations

import datetime as dt

from dev_org.core.merge.main_watch.main_watch import MainRun, Merge, RevertMerge, Wait, decide, issue_for
from dev_org.core.plan.slices.split.carry_out import large_slice_reasons
from dev_org.model.slices.slice_parser import parse_slice

T0 = dt.datetime(2026, 12, 24, 6, 0, tzinfo=dt.UTC)
GUARD = "tests/test_tui_suite_time.py::test_the_view_suite_stays_under_its_ceiling"
VIEW_TEST = "src/dev_org/entries/tui/tests/test_tui_quality_views_line.py"


def _red(failing: tuple[str, ...], messages: tuple[tuple[str, str], ...] = ()) -> list[MainRun]:
    return [
        MainRun("g" * 40, T0, green=True),
        MainRun(
            "r" * 40,
            T0 + dt.timedelta(minutes=30),
            green=False,
            failing_tests=failing,
            failure_messages=messages,
        ),
    ]


def _ci_merge() -> Merge:
    return Merge(
        3375,
        "a" * 40,
        T0 + dt.timedelta(minutes=20),
        "Refresh the measured test times",
        (".github/workflows/checks.yml", "scripts/ci_durations.py"),
    )


def _view_merge() -> Merge:
    return Merge(3358, "b" * 40, T0 + dt.timedelta(minutes=10), "Quality views", ("src/x.py", VIEW_TEST))


LATE = T0 + dt.timedelta(hours=2)


def test_a_merge_that_touched_no_failing_test_is_not_reverted() -> None:
    """AC1: the workflow-and-script merge is not reverted for a view-time guard."""
    action = decide(_red((GUARD,)), [_view_merge(), _ci_merge()], LATE, issue_open=True)
    assert isinstance(action, Wait)


def test_an_unnamed_failure_reverts_nothing_and_the_issue_says_so() -> None:
    """AC1: a run that names only its workflow points to no merge, and the issue says so."""
    runs = _red(("checks",))
    merges = [_view_merge(), _ci_merge()]
    assert isinstance(decide(runs, merges, LATE, issue_open=True), Wait)
    body = issue_for(runs[1:], merges).body
    assert "There is nothing to revert" in body
    assert "It needs a fix, not a revert." in body


def test_a_test_the_failing_check_counts_points_to_its_merge() -> None:
    """AC1: a guard whose failure names a counted test points to the merge that added it."""
    runs = _red((GUARD,), ((GUARD, f"76 tests have no time, among them {VIEW_TEST}::test_one"),))
    action = decide(runs, [_view_merge(), _ci_merge()], LATE, issue_open=True)
    assert isinstance(action, RevertMerge)
    assert action.merge.number == 3358


def test_the_red_main_issue_is_small_enough_never_to_be_held_for_a_split() -> None:
    """AC2: many merges and failing tests still make an issue within every slice count."""
    merges = [
        Merge(
            n,
            f"{n:040d}",
            T0 + dt.timedelta(minutes=n),
            f"merge {n}",
            tuple(f"src/m{n}_{i}.py" for i in range(9)),
        )
        for n in range(1, 6)
    ]
    failing = tuple(f"tests/test_m{n}.py::test_it" for n in range(1, 7))
    issue = issue_for(_red(failing)[1:], merges)
    assert large_slice_reasons(title=issue.title, body=issue.body) == ()
    assert parse_slice(issue.body).expected_files
