"""The session report ends on a count a program reads, and a script adds it up per CI run (issue #5044).

DEL-R38 builds a mount sandbox only once a further leak is measured. The
saved logs here hold reports written by the session report's own renderer,
so the script is tested against the line a real run prints.
"""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

import live_state_writes
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import live_folder_leaks

if TYPE_CHECKING:
    from pathlib import Path

GIT_CONFIG = "/home/op/.config/dev-org/gitconfig"


def _report(paths: list[str]) -> str:
    """A session report with these snapshot-only changes, the session's own records left alone."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(live_state_writes, "_RECORDS", [])
        for path in paths:
            live_state_writes.record_outside("created", path, "tests/test_a.py::test_one")
        return live_state_writes.render()


def _save_log(folder: Path, name: str, paths: list[str]) -> None:
    """Write one run's log, the report among other lines, as a CI log holds it."""
    folder.mkdir(exist_ok=True)
    log = f"checks\tRun tests\t== 3 passed ==\n{_report(paths)}\ndone\n"
    (folder / name).write_text(log, encoding="utf-8")


def test_the_session_report_ends_with_the_snapshot_only_count() -> None:
    assert _report([]).splitlines()[-1] == "live-folder snapshot-only changes: 0"
    assert _report([GIT_CONFIG, "/home/op/x"]).splitlines()[-1] == "live-folder snapshot-only changes: 2"
    assert live_folder_leaks.TOTAL_LINE == live_state_writes.TOTAL_LINE


def test_an_unreadable_run_is_not_counted_as_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _save_log(tmp_path, "run-1", [GIT_CONFIG])
    (tmp_path / "run-2").write_text("the log was cut off before the tests\n", encoding="utf-8")
    _save_log(tmp_path, "run-3", [])

    assert live_folder_leaks.main(["--runs", "3", "--saved", str(tmp_path)]) == 0

    printed = capsys.readouterr().out.splitlines()
    assert printed == ["run-1  1", "run-2  unreadable", "run-3  0", "total: 1 in 2 of 3 runs read"]


def test_the_leak_count_reads_saved_logs_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_gh(*_args: object, **_kwargs: object) -> None:
        message = "the count started gh"
        raise AssertionError(message)

    monkeypatch.setattr(live_folder_leaks, "run_gh", no_gh)
    _save_log(tmp_path, "run-1", [])
    _save_log(tmp_path, "run-2", [GIT_CONFIG])

    assert live_folder_leaks.main(["--runs", "1", "--saved", str(tmp_path)]) == 0

    assert capsys.readouterr().out.splitlines() == ["run-2  1", "total: 1 in 1 of 1 runs read"]
