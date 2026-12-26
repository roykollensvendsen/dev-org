"""How many of a folder's file slots are in use (issue #4644).

A file system holds a fixed number of files and folders, its file slots
(inodes), besides its bytes. On 26.12 the rig's ``/tmp``, which lives in
memory, had 6.5 GB free but only 37 slots left, and every program that made
a temporary file failed. The disk watch counted bytes only, so it never saw.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Final

#: Used slots above this share of all of them are a warning.
WARN_PERCENT: Final = 80.0
#: The trace event that records ``/tmp``'s used slots each round.
TMP_SLOTS_EVENT: Final = "tmp.slots"


def used_percent(folder: Path | None = None) -> float | None:
    """The share of the folder's file slots in use, or None when unknown.

    None also for a file system that reports no slot count, as some do.
    """
    try:
        stats = os.statvfs(folder or Path(tempfile.gettempdir()))
    except OSError:
        return None
    if stats.f_files <= 0:
        return None
    return round(100.0 * (stats.f_files - stats.f_ffree) / stats.f_files, 1)


def is_warning(percent: float | None) -> bool:
    """Whether this share of used slots is above the warning line."""
    return percent is not None and percent > WARN_PERCENT


def slots_payload(folder: Path | None = None) -> dict[str, object]:
    """The trace payload for ``/tmp``'s slots: the used share and whether it warns."""
    percent = used_percent(folder)
    return {
        "tmp_root": str(folder or tempfile.gettempdir()),
        "used_percent": percent,
        "warning": is_warning(percent),
    }
