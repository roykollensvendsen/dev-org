"""The session report counts the changes no single writer was found for (DEL-R38, issue #5127).

DEL-R38 makes a mount sandbox the next step only if a leak is measured. A
change only the folder snapshot saw that still has several suspects is such a
leak; one put down to a single writer, by its git run or one child's lifetime,
is not. These tests drive the folder guard and read the count off the report.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import _live_folders_guard as guard
import child_process_starts
import git_runs
import live_state_writes

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_ONE = "suite/test_one.py::test_writes"
_TWO = "suite/test_two.py::test_also_runs"
_LONE = "suite/test_lone.py::test_runs_alone"


def _quiet(
    monkeypatch: pytest.MonkeyPatch, gits: list[git_runs.GitRun], lives: list[child_process_starts.Lifetime]
) -> None:
    """No child of another worker, and only the given git runs and child lifetimes."""
    monkeypatch.setattr(guard, "live_child_tests", tuple)
    monkeypatch.setattr(git_runs, "take", lambda: list(gits))
    monkeypatch.setattr(child_process_starts, "lifetimes", lambda: list(lives))
    child_process_starts.take()
    child_process_starts.take_child_starts()
    child_process_starts.take_commands()


def _leak(folder: Path, name: str, test: str, candidates: tuple[str, ...]) -> None:
    """Write one file into ``folder`` and let the guard judge it under ``test``."""
    before = guard.snapshot((str(folder),))
    (folder / name).write_text("leak", encoding="utf-8")
    guard.judge(test, before, guard.snapshot((str(folder),)), candidates)


def _count() -> str:
    """The number on the report's line of changes left with more than one suspect."""
    report = live_state_writes.render()
    (line,) = [line for line in report.splitlines() if line.startswith(live_state_writes.UNPINNED_LINE)]
    return line.removeprefix(live_state_writes.UNPINNED_LINE)


def _stand_in(tmp_path: Path) -> Path:
    """A throwaway folder that stands in for the operator's, with a fresh report."""
    folder = tmp_path / "operator-state"
    folder.mkdir()
    live_state_writes.begin_session()
    return folder


def test_a_session_with_no_change_reads_zero() -> None:
    live_state_writes.begin_session()
    try:
        assert _count() == "0"
    finally:
        live_state_writes.begin_session()


def test_two_suspects_count_and_one_suspect_does_not(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _stand_in(tmp_path)
    _quiet(monkeypatch, [], [])
    try:
        _leak(folder, "shared", _ONE, (_ONE, _TWO))
        _leak(folder, "alone", _LONE, (_LONE,))
        assert _count() == "1"
    finally:
        live_state_writes.begin_session()


def test_a_change_pinned_by_its_git_run_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _stand_in(tmp_path)
    _quiet(monkeypatch, [git_runs.GitRun(_ONE, str(folder), "", "commit")], [])
    try:
        _leak(folder, "by-git", _ONE, (_ONE, _TWO))
        assert [record.writer for record in live_state_writes.snapshot_only()] == [_ONE]
        assert _count() == "0"
    finally:
        live_state_writes.begin_session()


def test_a_change_pinned_by_one_childs_lifetime_is_not_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _stand_in(tmp_path)
    now = time.time()
    _quiet(monkeypatch, [], [child_process_starts.Lifetime(_TWO, now - 5, now + 5)])
    try:
        _leak(folder, "by-child", _ONE, (_ONE, _TWO))
        assert [record.writer for record in live_state_writes.snapshot_only()] == [_TWO]
        assert _count() == "0"
    finally:
        live_state_writes.begin_session()
