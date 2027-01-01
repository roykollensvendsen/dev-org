"""The scratch sweep removes test runs older than a day (issue #1882).

On 19 Dec 388 old ``pytest-of-roy`` run folders held 5.2 GB of the 16 GB
temporary disk, and three deliveries ended with a full disk.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import tempfile
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.attempts.delivery_upkeep import pytest_slots
from dev_org.core.delivery.attempts.delivery_upkeep.pytest_sweep import (
    PYTEST_RUN_MAX_AGE_S,
    TRACE_COPY_MAX_AGE_S,
    PytestSweep,
    sweep_for_file_slots,
    sweep_old_pytest_runs,
    sweep_old_trace_copies,
)
from dev_org.entries.commands import work
from dev_org.entries.commands.work import workspace_round
from dev_org.service.delivery import delivery_wiring

if TYPE_CHECKING:
    import pathlib


@pytest.fixture(autouse=True)
def _tmp_has_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real /tmp's slot use never decides a test here (issue #4955)."""
    monkeypatch.setattr(pytest_slots, "slots_used_pct", lambda _folder: 0.0)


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

    swept = sweep_old_pytest_runs(tmp_path)

    assert (swept.removed, swept.freed_bytes) == (1, 1000)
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

    def sweep_runs() -> PytestSweep:
        called.append(True)
        return PytestSweep()

    monkeypatch.setattr(delivery_wiring, "loop_startup_cleanup", lambda: None)
    monkeypatch.setattr(delivery_wiring, "loop_disk_pause_reason", lambda: None)
    monkeypatch.setattr(work, "sweep_old_pytest_runs", sweep_runs)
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
    count = sweep_old_pytest_runs(tmp_path).removed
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
    swept = {
        "removed": 1,
        "garbage": 0,
        "freed_bytes": 1000,
        "slot_removed": 0,
        "freed_slots": 3,
        "failed": [],
        "tmp_root": str(tmp_path),
    }
    assert events[0] == ("tmp.swept", swept)
    assert [kind for kind, _ in events[1:]] == ["tmp.slots"]  # issue #4644: /tmp's used file slots


def test_an_old_garbage_folder_goes_and_a_fresh_one_stays(tmp_path: pathlib.Path) -> None:
    """Issue #4888 AC1/AC3: a garbage folder past the run age goes and is counted; a fresh one stays."""
    old = _run(tmp_path, "garbage-40ae98a6", PYTEST_RUN_MAX_AGE_S + 3600)
    fresh = _run(tmp_path, "garbage-1234abcd", 60)
    run = _run(tmp_path, "pytest-3", PYTEST_RUN_MAX_AGE_S + 3600)

    swept = sweep_old_pytest_runs(tmp_path)

    assert (swept.removed, swept.garbage, swept.freed_bytes, swept.failed) == (2, 1, 2000, ())
    assert (old.exists(), run.exists(), fresh.is_dir()) == (False, False, True)


@pytest.mark.skipif(os.geteuid() == 0, reason="root removes a folder whatever its mode")
def test_a_folder_the_sweep_cannot_remove_is_named_in_the_event(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4888 AC2: a garbage folder that will not go is named in ``tmp.swept`` with its reason."""
    stuck = _run(tmp_path, "garbage-stuck", PYTEST_RUN_MAX_AGE_S + 3600)
    inner = stuck / "test_x0"
    inner.chmod(0o500)
    monkeypatch.setattr(workspace_round, "WorkspaceRound", lambda *_a: lambda: 0)
    events: list[tuple[str, dict[str, object]]] = []
    try:
        removed = workspace_round.sweep_shared_tmp(lambda kind, data: events.append((kind, data)), tmp_path)
    finally:
        inner.chmod(0o700)
    assert removed == 0
    kind, data = events[0]
    assert (kind, data["removed"], stuck.is_dir()) == ("tmp.swept", 0, True)
    failed = data["failed"]
    assert isinstance(failed, list)
    assert [f["path"] for f in failed] == [str(stuck)]
    assert "Permission denied" in failed[0]["reason"]


def test_a_full_tmp_frees_old_finished_runs_first(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4955 AC1/AC3: above 60 % of slots, young runs go oldest first until use is under 50 %."""
    runs = [_run(tmp_path, f"pytest-{n}", age) for n, age in enumerate((3000, 2000, 1000, 100))]

    def used(_folder: pathlib.Path) -> float:
        return 25.0 + 10.0 * sum(run.exists() for run in runs)  # 65 % with all four

    monkeypatch.setattr(pytest_slots, "slots_used_pct", used)
    monkeypatch.setattr(pytest_slots, "live_tests", lambda: pytest_slots.LiveTests(running=1))
    monkeypatch.setattr(workspace_round, "WorkspaceRound", lambda *_a: lambda: 0)
    events: list[tuple[str, dict[str, object]]] = []

    removed = workspace_round.sweep_shared_tmp(lambda kind, data: events.append((kind, data)), tmp_path)

    assert removed == 2
    assert [run.exists() for run in runs] == [False, False, True, True]
    kind, data = events[0]
    assert (kind, data["removed"], data["slot_removed"], data["freed_slots"]) == ("tmp.swept", 2, 2, 6)


def test_a_run_a_live_process_works_in_is_kept(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4955 AC2/AC3: a run a live process works in stays, even old and with /tmp full."""
    busy = _run(tmp_path, "pytest-1", PYTEST_RUN_MAX_AGE_S + 3600)
    idle = _run(tmp_path, "pytest-2", 2000)
    newest = _run(tmp_path, "pytest-3", 10)
    real_live = pytest_slots.live_tests

    def one_test_run() -> pytest_slots.LiveTests:
        live = real_live()
        assert live is not None
        return dataclasses.replace(live, running=1)  # the newest run stays for this test process

    monkeypatch.setattr(pytest_slots, "live_tests", one_test_run)
    monkeypatch.setattr(pytest_slots, "slots_used_pct", lambda _folder: 90.0)
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    with subprocess.Popen(sleeper, cwd=busy / "test_x0") as process:
        try:
            swept = sweep_old_pytest_runs(tmp_path)
        finally:
            process.kill()
    assert (swept.removed, swept.slot_removed) == (1, 1)
    assert (busy.is_dir(), idle.exists(), newest.is_dir()) == (True, False, True)


def test_without_the_process_table_the_slot_bound_removes_nothing(tmp_path: pathlib.Path) -> None:
    """Issue #4955 AC2: when what is in use cannot be read, nothing goes for want of slots."""
    run = _run(tmp_path, "pytest-1", 100)
    swept = sweep_for_file_slots(tmp_path, live=None, used=lambda _folder: 99.0)
    assert (swept, run.is_dir()) == (PytestSweep(), True)
    assert pytest_slots.live_tests(tmp_path / "no-proc") is None
