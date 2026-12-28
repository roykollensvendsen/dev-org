"""CI keeps each test group's folder-change count for three months, and says it in the summary (issue #5175).

DEL-R38 builds a mount sandbox only once a leak only the folder snapshot sees
is measured. The made-up session reports here are written by the session
report's own renderer, so the script is tested against the format a real CI
run leaves on the runner.
"""

from __future__ import annotations

import json
import pathlib
import sys
from typing import TYPE_CHECKING

import live_state_writes
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import folder_report

if TYPE_CHECKING:
    from pathlib import Path

GIT_CONFIG = "/home/op/.config/dev-org/gitconfig"
SUSPECT = "tests/test_a.py::test_one"
WORKFLOW = pathlib.Path(__file__).parent.parent / ".github" / "workflows" / "checks.yml"


def _save_report(folder: Path, changes: list[tuple[str, str]]) -> None:
    """Write one session's report into ``folder``, leaving the real session's records alone."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        for path, test in changes:
            live_state_writes.record_outside("created", path, test)
        text = live_state_writes.render()
    folder.mkdir(parents=True)
    live_state_writes.report_file(folder).write_text(text + "\n", encoding="utf-8")


def _run(root: Path) -> tuple[dict[str, object], str]:
    """Run the script over ``root``; return the JSON it wrote and the summary it appended."""
    out = root / "out" / "folder-report.json"
    summary = root / "summary.md"
    assert folder_report.main(["--root", str(root), "--out", str(out), "--summary", str(summary)]) == 0
    return json.loads(out.read_text(encoding="utf-8")), summary.read_text(encoding="utf-8")


def _step(name: str) -> str:
    """The text of the test job's step with this name."""
    text = WORKFLOW.read_text(encoding="utf-8")
    start = text.index(f"- name: {name}")
    end = text.find("\n      - name:", start + 1)
    return text[start : end if end != -1 else text.index("\n\n", start)]


def test_the_test_job_keeps_folder_report_json_for_three_months_on_every_run() -> None:
    write = _step("Write this group's folder report")
    keep = _step("Keep this group's folder report for three months")

    assert "if: always()" in write
    assert "continue-on-error: true" in write
    assert "scripts/folder_report.py" in write
    assert '--summary "$GITHUB_STEP_SUMMARY"' in write
    assert "actions/upload-artifact@" in keep
    assert "if: always()" in keep
    assert "name: folder-report-${{ matrix.group }}" in keep
    assert "path: .devorg/folder-report.json" in keep
    assert '--commit "$GITHUB_SHA"' in write
    assert "retention-days: 90" in keep


def test_a_change_gives_one_warning_naming_its_path_and_suspect(tmp_path: Path) -> None:
    _save_report(tmp_path / "pytest-of-ci" / "pytest-0" / "popen-gw0", [(GIT_CONFIG, SUSPECT)])
    _save_report(tmp_path / "pytest-of-ci" / "pytest-0" / "popen-gw1", [])

    document, summary = _run(tmp_path)

    assert document["count"] == 1
    assert document["changes"] == [{"path": GIT_CONFIG, "suspects": [SUSPECT], "commit": ""}]
    assert summary.count("[!WARNING]") == 1
    assert f"> - `{GIT_CONFIG}` (suspects: `{SUSPECT}`)" in summary


def test_no_change_is_a_count_of_zero_without_a_warning(tmp_path: Path) -> None:
    _save_report(tmp_path / "pytest-of-ci" / "pytest-0", [])

    document, summary = _run(tmp_path)

    assert document["count"] == 0
    assert "WARNING" not in summary
    assert summary.startswith("folder report: 0 changes")


def test_a_missing_report_is_written_as_not_written_never_as_zero(tmp_path: Path) -> None:
    document, summary = _run(tmp_path)

    assert document["count"] is None
    assert summary.splitlines() == ["folder report: not written"]


def test_an_unreadable_report_gives_no_count(tmp_path: Path) -> None:
    folder = tmp_path / "pytest-of-ci" / "pytest-0"
    folder.mkdir(parents=True)
    live_state_writes.report_file(folder).write_text("cut short\n", encoding="utf-8")

    document, summary = _run(tmp_path)

    assert document["count"] is None
    assert summary.splitlines()[0] == folder_report.UNREADABLE


def test_a_report_in_a_tests_own_folder_is_not_read(tmp_path: Path) -> None:
    _save_report(tmp_path / "pytest-of-ci" / "pytest-0", [])
    _save_report(tmp_path / "pytest-of-ci" / "pytest-0" / "test_x0", [(GIT_CONFIG, SUSPECT)])

    document, _ = _run(tmp_path)

    assert document["count"] == 0
