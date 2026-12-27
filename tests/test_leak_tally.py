"""CI keeps each run's report of writes to dev-org's folders, and a script adds them up (issue #5048).

DEL-R38 builds a mount sandbox only once a snapshot-only leak is measured.
The made-up reports here are written by the session report's own renderer, so
the tally is tested against the format a real CI run keeps. The cases named
``test_by_day_`` cover the per-day view, which issue #5152 moved in here.
"""

from __future__ import annotations

import json
import pathlib
import sys
from datetime import date
from typing import TYPE_CHECKING

import live_state_writes
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import leak_tally

if TYPE_CHECKING:
    from pathlib import Path

GIT_CONFIG = "/home/op/.config/dev-org/gitconfig"
SUSPECT = "tests/test_a.py::test_one"
WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "checks.yml"
LOCK = "/home/op/.local/state/dev-org/loop.lock"
MONDAY = date(2026, 12, 21)
TUESDAY = date(2026, 12, 22)


def _save_report(file: Path, changes: list[tuple[str, str]]) -> None:
    """Write one run's report with these snapshot-only changes, leaving the session's own records alone."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        for path, test in changes:
            live_state_writes.record_outside("created", path, test)
        text = live_state_writes.render()
    file.write_text(text + "\n", encoding="utf-8")


def _upload_step() -> str:
    """The text of the step in the test job that keeps the session report."""
    text = WORKFLOW.read_text(encoding="utf-8")
    start = text.index("- name: Keep this group's report of writes to dev-org's folders")
    end = text.find("\n      - name:", start + 1)
    return text[start : end if end != -1 else text.index("\n\n", start)]


def test_the_test_job_keeps_the_session_report_on_every_run() -> None:
    step = _upload_step()

    assert "actions/upload-artifact@" in step
    assert "if: always()" in step
    assert "name: leak-report-${{ matrix.group }}" in step
    assert live_state_writes.REPORT_FILENAME in step
    # Only the session's own reports: a test's folder holds made-up ones.
    assert "**" not in step


def test_two_reports_one_with_a_change_print_its_path_runs_and_suspect(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1.txt", [(GIT_CONFIG, SUSPECT)])
    _save_report(tmp_path / "run-2.txt", [])

    assert leak_tally.main([str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{GIT_CONFIG}: changed in 1 of 2 runs; suspects: {SUSPECT} (1)",
    ]


def test_reports_without_a_change_print_no_leak_seen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1.txt", [])
    (tmp_path / "run-2").mkdir()
    _save_report(tmp_path / "run-2" / "gw0.txt", [])

    assert leak_tally.main([str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == ["no leak seen in 2 runs"]


def test_a_run_folder_without_a_report_is_named_unread(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_report(tmp_path / "run-1.txt", [])
    (tmp_path / "run-2").mkdir()

    leak_tally.main([str(tmp_path)])

    assert capsys.readouterr().out.splitlines() == [
        "no leak seen in 1 runs",
        "unread, no report: run-2",
    ]


def _save_dated_report(folder: Path, day: date, changes: list[tuple[str, str]]) -> None:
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
    _save_dated_report(tmp_path / "local" / "run-1", MONDAY, [])
    _save_dated_report(tmp_path / "ci" / "run-2", MONDAY, [(GIT_CONFIG, "tests/test_a.py::test_one")])
    _save_dated_report(tmp_path / "ci" / "run-3", TUESDAY, [(LOCK, "tests/test_c.py::test_three")])


def test_by_day_the_count_adds_up_reports_by_day(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _week(tmp_path)

    assert leak_tally.main(["--by-day", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "2026-12-21  runs: 2  snapshot-only changes: 1",
        f"  {GIT_CONFIG}  (suspects: tests/test_a.py::test_one)",
        "2026-12-22  runs: 1  snapshot-only changes: 1",
        f"  {LOCK}  (suspects: tests/test_c.py::test_three)",
        "unreadable reports: 0",
        "sandbox due: 2 changes on 2 days",
    ]


def test_by_day_a_clean_window_says_the_sandbox_is_not_due(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_dated_report(tmp_path / "run-1", MONDAY, [])

    assert leak_tally.main(["--by-day", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines()[-1] == "sandbox not due"


def test_by_day_a_merged_fix_is_left_out(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _week(tmp_path)
    fixed = tmp_path / "fixed.json"
    fixed.write_text(json.dumps([{"path": LOCK, "test": "tests/test_c.py::test_three"}]), encoding="utf-8")

    assert leak_tally.main(["--by-day", str(tmp_path), "--fixed", str(fixed)]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert "2026-12-22  runs: 1  snapshot-only changes: 0" in lines
    assert lines[-1] == "sandbox due: 1 changes on 1 days"


def test_by_day_the_json_verdict_is_null_when_a_report_is_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_dated_report(tmp_path / "run-1", MONDAY, [])
    broken = live_state_writes.report_file(tmp_path / "run-2")
    broken.parent.mkdir()
    broken.write_bytes(b"\xff\xfe not a report")

    assert leak_tally.main(["--by-day", str(tmp_path), "--json"]) == 0

    assert json.loads(capsys.readouterr().out)["verdict"] is None


def test_by_day_an_unreadable_report_is_not_counted_as_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save_dated_report(tmp_path / "run-1", MONDAY, [])
    broken = live_state_writes.report_file(tmp_path / "run-2")
    broken.parent.mkdir()
    broken.write_bytes(b"\xff\xfe not a report")
    cut = live_state_writes.report_file(tmp_path / "run-3")
    cut.parent.mkdir()
    cut.write_text(f"snapshot only: 2 changes\n  - created  {LOCK}  (suspects: t)\n", encoding="utf-8")

    assert leak_tally.main(["--by-day", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == [
        "2026-12-21  runs: 1  snapshot-only changes: 0",
        f"unreadable: {broken}",
        f"unreadable: {cut}",
        "unreadable reports: 2",
        "sandbox verdict unknown: a report could not be read",
    ]


def test_by_day_the_count_prints_one_json_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _week(tmp_path)

    assert leak_tally.main(["--by-day", str(tmp_path), "--json"]) == 0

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


def test_by_day_reads_the_names_the_report_writes() -> None:
    assert leak_tally.REPORT_FILENAME == live_state_writes.REPORT_FILENAME
    assert leak_tally.DATE_LINE == live_state_writes.DATE_LINE
    assert live_state_writes.render(MONDAY).splitlines()[1] == "session date: 2026-12-21"


def test_by_day_options_are_refused_without_by_day(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        leak_tally.main([str(tmp_path), "--json"])
