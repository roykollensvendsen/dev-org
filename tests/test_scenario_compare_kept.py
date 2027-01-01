"""Runs saved and read back by the history are the runs the comparison understands (issue #3575).

The other comparison tests write a kept run by hand. Here the history writes
it, so a time renamed on one side fails instead of reading as not measured.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.generation.scenarios.scenario_compare import RunComparison, compare_newest
from dev_org.core.generation.scenarios.scenario_history import append_run, read_history, run_record
from dev_org.core.generation.scenarios.scenario_run import CaseRow

if TYPE_CHECKING:
    from pathlib import Path


def _row(key: str, outcome: str, pick: float | None, green: float | None, merge: float | None) -> CaseRow:
    """One finished case, as a scenario run reports it."""
    return CaseRow(key, "1", "merged", outcome, outcome == "merged", pick, green, merge)


def _compared(path: Path, *runs: tuple[str, list[CaseRow]]) -> RunComparison:
    """Save each named run in turn, read them all back, and compare the newest."""
    for number, (name, rows) in enumerate(runs):
        append_run(path, run_record(name, f"c{number}", str(number), rows))
    return compare_newest(read_history(path).runs)


def test_saved_runs_are_paired_by_scenario_name(tmp_path: Path) -> None:
    compared = _compared(tmp_path / "paired.jsonl", ("ours", []), ("ours", []), ("other", []), ("ours", []))
    earlier, newest = compared.pair.earlier, compared.pair.newest
    assert earlier is not None
    assert newest is not None
    assert (earlier["commit"], newest["commit"]) == ("c1", "c3")

    alone = _compared(tmp_path / "alone.jsonl", ("ours", []), ("other", []))
    assert alone.pair.missing == "there is no earlier run of scenario other to compare with"


def test_saved_times_reach_the_comparison_step_by_step(tmp_path: Path) -> None:
    compared = _compared(
        tmp_path / "runs.jsonl",
        ("ours", [_row("slower", "merged", 0.0, 20.0, 30.0), _row("cut-off", "merged", 1.0, 0.0, 3.0)]),
        ("ours", [_row("slower", "merged", 1.0, 22.0, 33.0), _row("cut-off", "timed-out", 1.0, None, None)]),
    )
    slower, cut_off = compared.changes
    # A step that took no time was still measured, so its change is a number.
    assert slower.seconds == {"pick_to_pr": 1.0, "pr_to_green": 2.0, "green_to_merge": 3.0}
    assert (cut_off.old_outcome, cut_off.new_outcome) == ("merged", "timed-out")
    assert cut_off.seconds == {"pick_to_pr": 0.0, "pr_to_green": None, "green_to_merge": None}


def test_saved_cases_in_only_one_run_are_added_or_removed(tmp_path: Path) -> None:
    kept, gone, fresh = (_row(key, "merged", 1.0, 2.0, 3.0) for key in ("kept", "gone", "fresh"))
    compared = _compared(tmp_path / "runs.jsonl", ("ours", [kept, gone]), ("ours", [kept, fresh]))
    assert (compared.added, compared.removed) == (["fresh"], ["gone"])
