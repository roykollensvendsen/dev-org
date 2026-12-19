"""The temporary disk's guard and sweep (issue #1882).

On 19 Dec ``/tmp``, a 16 GB memory disk, filled while the home disk had
77 GB free, and three deliveries ended without a pull request. The loop's
place count now stops at the temporary disk too, and writes ``disk.low``
naming it; the scratch sweep removes old ``pytest-of-*`` run folders.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.limits import Places

if TYPE_CHECKING:
    from collections.abc import Callable

#: Below this many free bytes on the temporary disk no delivery starts.
TMP_MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024

#: The event the guard writes when the temporary disk is too full.
DISK_LOW_EVENT = "disk.low"

#: A pytest run folder older than this many seconds is swept.
PYTEST_RUN_MAX_AGE = 24 * 60 * 60

TMP = Path("/tmp")  # noqa: S108 - the temporary disk is the mount this guard watches


def _free_bytes(path: Path) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def guarded_places(
    places: Callable[[], Places],
    emit: Callable[[str, dict[str, object]], None],
    tmp: Path = TMP,
    free: Callable[[Path], int | None] = _free_bytes,
) -> Callable[[], Places]:
    """``places`` that count no place while ``tmp`` has under 2 GB free, writing ``disk.low``."""

    def measured() -> Places:
        left = free(tmp)
        if left is not None and left < TMP_MIN_FREE_BYTES:
            emit(DISK_LOW_EVENT, {"path": str(tmp), "free_bytes": left, "min_free_bytes": TMP_MIN_FREE_BYTES})
            return Places(count=0, short=f"disk under {tmp}", free=f"{left / 1024**3:.1f} GiB")
        return places()

    return measured


def sweep_pytest_runs(tmp: Path = TMP, now: float | None = None, max_age: float = PYTEST_RUN_MAX_AGE) -> int:
    """Remove ``pytest-of-*/pytest-<n>`` run folders older than a day; return how many went."""
    cutoff = (time.time() if now is None else now) - max_age
    removed = 0
    for owner in sorted(tmp.glob("pytest-of-*")):
        if not owner.is_dir():
            continue
        for run in sorted(owner.iterdir()):
            try:
                old = run.is_dir() and not run.is_symlink() and run.stat().st_mtime < cutoff
            except OSError:
                continue
            if old:
                shutil.rmtree(run, ignore_errors=True)
                removed += 1
    return removed


def sweep_trace_copies(tmp: Path = TMP, now: float | None = None, max_age: float = PYTEST_RUN_MAX_AGE) -> int:
    """Remove ``tmp*`` folders older than a day that hold a ``follow.jsonl`` copy; return how many."""
    cutoff = (time.time() if now is None else now) - max_age
    removed = 0
    for folder in sorted(tmp.glob("tmp*")):
        try:
            old = folder.is_dir() and not folder.is_symlink() and folder.stat().st_mtime < cutoff
            holds_trace = old and (folder / "follow.jsonl").is_file()
        except OSError:
            continue
        if holds_trace:
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
    return removed


__all__ = [
    "DISK_LOW_EVENT",
    "TMP_MIN_FREE_BYTES",
    "guarded_places",
    "sweep_pytest_runs",
    "sweep_trace_copies",
]
