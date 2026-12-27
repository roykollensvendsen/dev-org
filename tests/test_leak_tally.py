"""CI keeps each run's report of writes to dev-org's folders, and a script adds them up (issue #5048).

DEL-R38 builds a mount sandbox only once a snapshot-only leak is measured.
The made-up reports here are written by the session report's own renderer, so
the tally is tested against the format a real CI run keeps.
"""

from __future__ import annotations

import pathlib
import sys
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
