"""The loop watches the temporary disk as it does the home disk (issue #1882)."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from dev_org.core.limits import Places, lane_refusal
from dev_org.runtime.tmp_guard import (
    DISK_LOW_EVENT,
    TMP_MIN_FREE_BYTES,
    guarded_places,
    sweep_pytest_runs,
    sweep_trace_copies,
)

if TYPE_CHECKING:
    import pathlib


def test_a_full_temporary_disk_stops_starts_and_writes_disk_low(tmp_path: pathlib.Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    roomy = Places(count=4, short="cores", free="8 cores")

    def emit(kind: str, data: dict[str, object]) -> None:
        events.append((kind, data))

    places = guarded_places(lambda: roomy, emit, tmp_path, lambda _: TMP_MIN_FREE_BYTES - 1)
    measured = places()
    assert measured.count == 0
    assert str(tmp_path) in measured.short
    assert events[0][0] == DISK_LOW_EVENT
    assert events[0][1]["path"] == str(tmp_path)
    assert lane_refusal(measured, {}, running=1, running_at_once=2) is not None


def test_a_roomy_temporary_disk_keeps_the_count(tmp_path: pathlib.Path) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    roomy = Places(count=4, short="cores", free="8 cores")

    def emit(kind: str, data: dict[str, object]) -> None:
        events.append((kind, data))

    places = guarded_places(lambda: roomy, emit, tmp_path, lambda _: 10**12)
    assert places() == roomy
    assert events == []


def test_scratch_sweep_removes_old_pytest_runs(tmp_path: pathlib.Path) -> None:
    owner = tmp_path / "pytest-of-roy"
    old, fresh = owner / "pytest-1", owner / "pytest-2"
    for run in (old, fresh):
        (run / "case").mkdir(parents=True)
    two_days_ago = time.time() - 2 * 24 * 3600
    os.utime(old, (two_days_ago, two_days_ago))
    assert sweep_pytest_runs(tmp_path) == 1
    assert not old.exists()
    assert fresh.exists()


def test_trace_copies_leave_no_folder(tmp_path: pathlib.Path) -> None:
    copy, other = tmp_path / "tmpab12cd", tmp_path / "tmpkeepme"
    for folder in (copy, other):
        folder.mkdir()
    (copy / "follow.jsonl").write_text("{}\n", encoding="utf-8")
    two_days_ago = time.time() - 2 * 24 * 3600
    for folder in (copy, other):
        os.utime(folder, (two_days_ago, two_days_ago))
    assert sweep_trace_copies(tmp_path) == 1
    assert not copy.exists()
    assert other.exists()
