"""The count of snapshot-only changes adds saved session reports up by day (issue #5024).

DEL-R38 builds a mount sandbox only once a further leak is measured. The
reports here are written by the session report's own renderer, so the script
is tested against the format local checks and CI really leave behind.
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import date
from typing import TYPE_CHECKING

import live_state_writes
import pytest

from dev_org.core.flow.sandbox_due import counted_days

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import snapshot_leak_count

if TYPE_CHECKING:
    from pathlib import Path

GIT_CONFIG = "/home/op/.config/dev-org/gitconfig"
LOCK = "/home/op/.local/state/dev-org/loop.lock"
MONDAY = date(2026, 12, 21)
TUESDAY = date(2026, 12, 22)


def _save_report(folder: Path, day: date, changes: list[tuple[str, str]]) -> None:
    """Write one session's report for ``day`` with these snapshot-only changes.

    The recorder is swapped for an empty one meanwhile, so the session's own
    records, which the real report counts, are left as they were.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        for path, test in changes:
            live_state_writes.record_outside("created", path, test)
        text = live_state_writes.render(day)
    folder.mkdir(parents=True)
    live_state_writes.report_file(folder).write_text(text + "\n", encoding="utf-8")


def _week(tmp_path: Path) -> None:
    """Three runs over two days: one clean, two with snapshot-only changes."""
    _save_report(tmp_path / "local" / "run-1", MONDAY, [])
    _save_report(tmp_path / "ci" / "run-2", MONDAY, [(GIT_CONFIG, "tests/test_a.py::test_one")])
    _save_report(tmp_path / "ci" / "run-3", TUESDAY, [(LOCK, "tests/test_c.py::test_three")])


def test_the_count_adds_up_reports_by_day(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _week(tmp_path)

    assert snapshot_leak_count.main([str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "2026-12-21  runs: 2  snapshot-only changes: 1",
        f"  {GIT_CONFIG}  (suspects: tests/test_a.py::test_one)",
        "2026-12-22  runs: 1  snapshot-only changes: 1",
        f"  {LOCK}  (suspects: tests/test_c.py::test_three)",
        "unreadable reports: 0",
        "sandbox due: 2 changes on 2 days",
    ]


def test_a_clean_window_says_the_sandbox_is_not_due(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", MONDAY, [])

    assert snapshot_leak_count.main([str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines()[-1] == "sandbox not due"


def test_a_leak_whose_fix_merged_is_left_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _week(tmp_path)
    fixed = tmp_path / "fixed.json"
    fixed.write_text(json.dumps([{"path": LOCK, "test": "tests/test_c.py::test_three"}]), encoding="utf-8")

    assert snapshot_leak_count.main([str(tmp_path), "--fixed", str(fixed)]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert "2026-12-22  runs: 1  snapshot-only changes: 0" in lines
    assert lines[-1] == "sandbox due: 1 changes on 1 days"


def test_the_json_verdict_is_null_when_a_report_is_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", MONDAY, [])
    broken = live_state_writes.report_file(tmp_path / "run-2")
    broken.parent.mkdir()
    broken.write_bytes(b"\xff\xfe not a report")

    assert snapshot_leak_count.main([str(tmp_path), "--json"]) == 0

    assert json.loads(capsys.readouterr().out)["verdict"] is None


def test_an_unreadable_report_is_not_counted_as_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1", MONDAY, [])
    broken = live_state_writes.report_file(tmp_path / "run-2")
    broken.parent.mkdir()
    broken.write_bytes(b"\xff\xfe not a report")
    cut = live_state_writes.report_file(tmp_path / "run-3")
    cut.parent.mkdir()
    cut.write_text(f"snapshot only: 2 changes\n  - created  {LOCK}  (suspects: t)\n", encoding="utf-8")

    assert snapshot_leak_count.main([str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "2026-12-21  runs: 1  snapshot-only changes: 0",
        f"unreadable: {broken}",
        f"unreadable: {cut}",
        "unreadable reports: 2",
        "sandbox verdict unknown: a report could not be read",
    ]


def test_the_count_prints_one_json_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _week(tmp_path)

    assert snapshot_leak_count.main([str(tmp_path), "--json"]) == 0

    assert json.loads(capsys.readouterr().out) == {
        "schema": "dev-org.snapshot-leaks.v1",
        "days": [
            {
                "day": "2026-12-21",
                "runs": 2,
                "changes": 1,
                "paths": [{"path": GIT_CONFIG, "suspects": ["tests/test_a.py::test_one"]}],
            },
            {
                "day": "2026-12-22",
                "runs": 1,
                "changes": 1,
                "paths": [{"path": LOCK, "suspects": ["tests/test_c.py::test_three"]}],
            },
        ],
        "unreadable": [],
        "verdict": "sandbox due: 2 changes on 2 days",
    }


def test_the_script_reads_the_names_the_report_writes() -> None:
    assert snapshot_leak_count.REPORT_FILENAME == live_state_writes.REPORT_FILENAME
    assert snapshot_leak_count.DATE_LINE == live_state_writes.DATE_LINE
    assert live_state_writes.render(MONDAY).splitlines()[1] == "session date: 2026-12-21"


def test_the_json_count_is_what_the_sandbox_lesson_reads(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _week(tmp_path)
    assert snapshot_leak_count.main([str(tmp_path), "--json"]) == 0

    days = counted_days(json.loads(capsys.readouterr().out))

    assert [(d.day, d.changes) for d in days] == [
        ("2026-12-21", ((GIT_CONFIG, ("tests/test_a.py::test_one",)),)),
        ("2026-12-22", ((LOCK, ("tests/test_c.py::test_three",)),)),
    ]
