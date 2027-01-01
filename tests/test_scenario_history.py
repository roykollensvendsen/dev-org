"""The kept scenario runs: written one line per run, read back past a damaged line (issue #3315)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.generation.scenarios.scenario_history import (
    append_run,
    history_text,
    read_history,
    run_record,
)
from dev_org.core.generation.scenarios.scenario_run import CaseRow

if TYPE_CHECKING:
    import pathlib


def _row(key: str) -> CaseRow:
    return CaseRow(
        key=key,
        issue="1",
        expected="merged",
        actual="merged",
        passed=True,
        pick_to_pr=1.5,
        pr_to_green=None,
        green_to_merge=3,
    )


def test_a_damaged_line_is_skipped_with_a_warning_naming_it(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "history.jsonl"
    append_run(path, run_record("first", "aaa", "2026-12-01T10:00:00+00:00", [_row("a")]))
    with path.open("a", encoding="utf-8") as out:
        out.write("{not json\n")
        out.write('{"scenario": "no cases"}\n')
    append_run(path, run_record("second", "bbb", "2026-12-02T10:00:00+00:00", [_row("b")]))
    kept = read_history(path)
    assert [run["scenario"] for run in kept.runs] == ["first", "second"]
    assert len(kept.warnings) == 2
    assert "line 2 " in kept.warnings[0]
    assert "line 3 " in kept.warnings[1]


def test_a_missing_history_holds_no_runs(tmp_path: pathlib.Path) -> None:
    kept = read_history(tmp_path / "absent.jsonl")
    assert (kept.runs, kept.warnings) == ([], [])


def test_a_kept_run_reads_as_one_line_with_each_case_and_its_times() -> None:
    record = run_record("s", "abc", "2026-12-01T10:00:00+00:00", [_row("a")])
    assert history_text(record) == "2026-12-01T10:00:00+00:00 s at abc: a merged 1.5s/-/3s"


def test_a_kept_case_also_stores_the_outcome_it_should_have_reached() -> None:
    record = run_record("s", "abc", "2026-12-01T10:00:00+00:00", [_row("a")])
    assert record["cases"] == [
        {
            "key": "a",
            "outcome": "merged",
            "expected": "merged",
            "pick_to_pr": 1.5,
            "pr_to_green": None,
            "green_to_merge": 3,
        }
    ]


def test_a_case_without_an_expected_outcome_is_still_read_back(tmp_path: pathlib.Path) -> None:
    """A run kept before this change lacks the expected field; reading it must not drop its case."""
    path = tmp_path / "history.jsonl"
    old = '{"scenario": "s", "commit": "abc", "started": "1", "cases": [{"key": "a", "outcome": "merged"}]}'
    with path.open("w", encoding="utf-8") as out:
        out.write(old + "\n")
    kept = read_history(path)
    assert kept.runs[0]["cases"] == [{"key": "a", "outcome": "merged"}]
