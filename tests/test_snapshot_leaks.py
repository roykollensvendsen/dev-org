"""Each CI run keeps its snapshot-only changes, and the runs on main are counted (issue #5238).

DEL-R38 builds a mount sandbox only if a further leak is measured. The made-up
session reports here are written by the session report's own renderer, so the
scripts are tested against the format a real CI run leaves on the runner.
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
import snapshot_leaks

if TYPE_CHECKING:
    from pathlib import Path

GIT_CONFIG = "/home/op/.config/dev-org/gitconfig"
CLAIMS = "/home/op/.local/state/dev-org/claims.json"
SUSPECT = "tests/test_a.py::test_one"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _save_session(folder: Path, changes: list[tuple[str, str]]) -> None:
    """Write one session's report into ``folder``, leaving the real session's records alone."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        for path, test in changes:
            live_state_writes.record_outside("created", path, test)
        text = live_state_writes.render()
    folder.mkdir(parents=True)
    live_state_writes.report_file(folder).write_text(text + "\n", encoding="utf-8")


def _leak_file(root: Path, changes: list[tuple[str, str]]) -> dict[str, object]:
    """Run the CI step over one session with ``changes``; return the JSON file it wrote."""
    _save_session(root / "pytest-of-ci" / "pytest-0" / "popen-gw0", changes)
    out = root / "out" / "folder-report.json"
    assert folder_report.main(["--root", str(root), "--out", str(out), "--commit", COMMIT]) == 0
    document: dict[str, object] = json.loads(out.read_text(encoding="utf-8"))
    return document


def _save_run(folder: Path, group: str, changes: list[str]) -> None:
    """Save one group's kept folder report under a run's folder, as ``gh run download`` does."""
    report = folder / f"folder-report-{group}" / "folder-report.json"
    report.parent.mkdir(parents=True)
    listed = [{"path": path, "suspects": [SUSPECT], "commit": COMMIT} for path in changes]
    document = {"schema": folder_report.SCHEMA, "count": len(listed), "changes": listed}
    report.write_text(json.dumps(document), encoding="utf-8")


def test_the_leak_file_lists_each_snapshot_only_change(tmp_path: Path) -> None:
    leaked = _leak_file(tmp_path / "leaked", [(GIT_CONFIG, SUSPECT)])
    clean = _leak_file(tmp_path / "clean", [])

    assert leaked["changes"] == [{"path": GIT_CONFIG, "suspects": [SUSPECT], "commit": COMMIT}]
    assert clean["changes"] == []
    assert clean["count"] == 0


def test_the_leak_summary_counts_runs_and_changes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _save_run(tmp_path / "101", "1", [GIT_CONFIG])
    _save_run(tmp_path / "101", "2", [CLAIMS])
    _save_run(tmp_path / "102", "1", [GIT_CONFIG])
    _save_run(tmp_path / "103", "1", [])

    assert snapshot_leaks.main(["--days", "7", "--saved", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()

    assert lines[:2] == ["runs: 3 (3 read, 0 unknown)", "snapshot-only changes: 3"]
    assert lines[2:] == [f"  2 runs  {GIT_CONFIG}", f"  1 runs  {CLAIMS}"]


def test_a_missing_leak_file_is_unknown_not_clean(tmp_path: Path) -> None:
    _save_run(tmp_path / "101", "1", [])
    (tmp_path / "102").mkdir()
    broken = tmp_path / "103" / "folder-report-1" / "folder-report.json"
    broken.parent.mkdir(parents=True)
    broken.write_text('{"count": null, "changes": []}', encoding="utf-8")

    runs = snapshot_leaks.saved_runs(tmp_path)
    text = snapshot_leaks.render(runs)

    assert [run.changes for run in runs] == [[], None, None]
    assert "runs: 3 (1 read, 2 unknown)" in text
    assert text.endswith("unknown, no folder report: 102, 103")
