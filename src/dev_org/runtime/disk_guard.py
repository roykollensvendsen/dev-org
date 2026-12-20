"""Say when a disk the deliveries write to is too full to start one (issue #1882).

On 19 Dec three deliveries ended with ``Disk quota exceeded`` because the
temporary disk was full while the home disk had 77 GB free, and the loop
only watched the home disk. This guard measures both: the working-copy
folder's disk and the temporary folder's disk. Below :data:`MIN_FREE_BYTES`
free on either, it names the folder, and the loop starts no delivery and
writes ``disk.low``. How the disk is read stays here, outside ``core/``
(ADR-DEV-012).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

_GIB = 1024**3
#: Below this many free bytes on a watched disk the loop starts no delivery:
#: the same 2 GB the start-up disk gate uses (t-GH-823 AC3).
MIN_FREE_BYTES = 2 * _GIB


def _free_bytes(folder: Path) -> int | None:
    """Free bytes on the disk that holds ``folder``, or None when it cannot be read."""
    probe = folder
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def low_disk(
    folders: Sequence[Path],
    *,
    minimum: int = MIN_FREE_BYTES,
    free_bytes: Callable[[Path], int | None] | None = None,
) -> dict[str, object] | None:
    """The ``disk.low`` payload for the first folder below ``minimum`` free, or None.

    A folder whose disk cannot be read is no measure and never stops the loop.
    """
    measure = free_bytes if free_bytes is not None else _free_bytes
    for folder in folders:
        free = measure(folder)
        if free is None or free >= minimum:
            continue
        return {
            "folder": str(folder),
            "free_gb": round(free / _GIB, 1),
            "minimum_gb": round(minimum / _GIB, 1),
            "reason": f"{folder} has less than {minimum / _GIB:g} GB free; no delivery starts",
        }
    return None


def disk_guard(work_folder: Path, temp_folder: Path | None = None) -> Callable[[], dict[str, object] | None]:
    """A hook for the loop: the ``disk.low`` payload when the work or temporary disk is full."""
    temp = temp_folder if temp_folder is not None else Path(tempfile.gettempdir())
    folders = [work_folder] if temp == work_folder else [work_folder, temp]
    return lambda: low_disk(folders)
