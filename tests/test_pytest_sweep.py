"""The scratch sweep removes test runs older than a day (issue #1882).

On 19 Dec 388 old ``pytest-of-roy`` run folders held 5.2 GB of the 16 GB
temporary disk, and three deliveries ended with a full disk.
"""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from dev_org import service
from dev_org.commands import work
from dev_org.core.delivery.pytest_sweep import PYTEST_RUN_MAX_AGE_S, sweep_old_pytest_runs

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
    """AC3: a run older than a day goes; a fresh run and the current link stay."""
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

    monkeypatch.setattr(service, "_loop_startup_cleanup", lambda: None)
    monkeypatch.setattr(service, "_loop_disk_pause_reason", lambda: None)
    monkeypatch.setattr(work, "sweep_old_pytest_runs", sweep)
    assert work.disk_has_room()
    assert called == [True]
