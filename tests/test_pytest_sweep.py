"""The scratch sweep removes test runs older than a day (issue #1882).

On 19 Dec 388 old ``pytest-of-roy`` run folders held 5.2 GB of the 16 GB
temporary disk, and three deliveries ended with a full disk.
"""

from __future__ import annotations

import os
import tempfile
import time
from typing import TYPE_CHECKING

from dev_org import delivery_wiring
from dev_org.commands import work, workspace_round
from dev_org.core.delivery.pytest_sweep import (
    PYTEST_RUN_MAX_AGE_S,
    TRACE_COPY_MAX_AGE_S,
    sweep_old_pytest_runs,
    sweep_old_trace_copies,
)

if TYPE_CHECKING:
    import pathlib

    import pytest


def _run(root: pathlib.Path, name: str, age_s: float) -> pathlib.Path:
    run = root / "pytest-of-someone" / name
    (run / "test_x0").mkdir(parents=True)
    (run / "test_x0" / "follow.jsonl").write_text("x" * 1000, encoding="utf-8")
    when = time.time() - age_s
    os.utime(run, (when, when))
    return run


def test_scratch_sweep_removes_old_pytest_runs(tmp_path: pathlib.Path) -> None:
    """AC3: a run older than three hours goes; a fresh run and the current link stay."""
    old = _run(tmp_path, "pytest-1", PYTEST_RUN_MAX_AGE_S + 3600)
    fresh = _run(tmp_path, "pytest-2", 60)
    current = tmp_path / "pytest-of-someone" / "pytest-current"
    current.symlink_to(fresh)
    other = tmp_path / "keep-me"
    other.mkdir()
    os.utime(other, (0, 0))

    count, freed = sweep_old_pytest_runs(tmp_path)

    assert (count, freed) == (1, 1000)
    assert not old.exists()
    assert fresh.is_dir()
    assert current.is_symlink()
    assert other.is_dir()


def test_the_loop_start_runs_the_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC3: the loop's start-up clean-up calls the sweep, so it runs in the real flow."""
    called: list[bool] = []

    def sweep() -> tuple[int, int]:
        called.append(True)
        return (0, 0)

    monkeypatch.setattr(delivery_wiring, "loop_startup_cleanup", lambda: None)
    monkeypatch.setattr(delivery_wiring, "loop_disk_pause_reason", lambda: None)
    monkeypatch.setattr(work, "sweep_old_pytest_runs", sweep)
    monkeypatch.setattr(work, "sweep_old_trace_copies", sweep)
    assert work.disk_has_room()
    assert called == [True, True]


def _aged(path: pathlib.Path, age_s: float) -> None:
    when = time.time() - age_s
    os.utime(path, (when, when))


def test_trace_copies_leave_no_folder(tmp_path: pathlib.Path) -> None:
    """AC2: an old folder holding only a trace copy goes; a fresh one and others stay."""
    old_day = TRACE_COPY_MAX_AGE_S + 3600
    old = tmp_path / "tmpold1234"
    old.mkdir()
    (old / "follow.jsonl").write_text("x" * 500, encoding="utf-8")
    _aged(old / "follow.jsonl", old_day)
    fresh = tmp_path / "tmpfresh123"
    fresh.mkdir()
    (fresh / "follow.jsonl").write_text("x", encoding="utf-8")
    mixed = tmp_path / "tmpmixed123"
    mixed.mkdir()
    (mixed / "follow.jsonl").write_text("x", encoding="utf-8")
    (mixed / "other.txt").write_text("x", encoding="utf-8")
    _aged(mixed / "follow.jsonl", old_day)

    assert sweep_old_trace_copies(tmp_path) == (1, 500)

    assert not old.exists()
    assert fresh.is_dir()
    assert mixed.is_dir()
    assert not [p for p in tmp_path.glob("tmp*") if p.name == old.name]


def test_a_test_run_older_than_three_hours_goes(tmp_path: pathlib.Path) -> None:
    """Issue #3437: a run left four hours ago goes; one from two hours ago stays."""
    assert PYTEST_RUN_MAX_AGE_S == 3 * 60 * 60
    old = _run(tmp_path, "pytest-1", 4 * 3600)
    recent = _run(tmp_path, "pytest-2", 2 * 3600)
    count, _ = sweep_old_pytest_runs(tmp_path)
    assert (count, old.exists(), recent.is_dir()) == (1, False, True)


def test_each_upkeep_round_clears_old_test_runs_from_the_shared_tmp(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #3437: the loop's every round, not only its start, removes runs over three hours old."""
    old = _run(tmp_path, "pytest-7", 4 * 3600)
    recent = _run(tmp_path, "pytest-8", 600)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(workspace_round, "WorkspaceRound", lambda *_a: lambda: 0)
    events: list[tuple[str, dict[str, object]]] = []
    step = workspace_round.sweeping(lambda: "merged", "o/r", lambda kind, data: events.append((kind, data)))
    assert step() == "merged"
    assert (old.exists(), recent.is_dir()) == (False, True)
    assert events[0] == ("tmp.swept", {"removed": 1, "freed_bytes": 1000, "tmp_root": str(tmp_path)})
    assert [kind for kind, _ in events[1:]] == ["tmp.slots"]  # issue #4644: /tmp's used file slots
