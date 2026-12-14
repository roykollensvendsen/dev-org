"""The disk gates of t-GH-823: free space of the work folder and of /tmp.

On the rig ``/tmp`` lives in memory with a per-user limit, and the attempt's
own work folder sits on disk under ``~/.local/state/dev-org``. Either one can
fill up — 14 December 2026 the shared ``/tmp`` held 9.3 GB and every local
check failed with ``Disk quota exceeded``. These are the two facts ``dev-org
doctor`` and the loop both check: how full the work folder's filesystem and
``/tmp`` are, and how many bytes each has free. Pure so a test can inject a
path and read a deterministic answer.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: A filesystem is "full" for doctor's warning when it is more than this many
#: percent full (t-GH-823 AC3): the rig that filled ``/tmp`` to 76 % on 14
#: December was already loaded, so the warning fires before delivery checks
#: start failing.
WARN_PERCENT = 80

#: The bytes of free space below which the loop pauses before starting a
#: delivery (t-GH-823 AC3): a suite run needs room for its own scratch, and
#: less than this on either the work folder's disk or /tmp will strand the
#: local checks the next attempt runs.
MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB

#: Renaming the 1024-per-step factor once so the byte formatter reads as a
#: unit table, not a magic number (PLR2004).
_KIBI = 1024.0
_UNITS = ("B", "KiB", "MiB", "GiB", "TiB")


class DiskSpace:
    """Free space of one folder's filesystem, as doctor and the loop read it.

    ``free_bytes`` is how much is free; ``total_bytes`` and ``used_bytes``
    give the fraction, so a caller can name the shortage and how full the
    folder is. All three are ``None`` when the folder cannot be measured
    (a path that does not exist, an unreadable filesystem), so an
    unknowable disk is never reported as zero (unknown, never 0).
    """

    def __init__(self, *, free_bytes: int | None, total_bytes: int | None, used_bytes: int | None) -> None:
        """Bind the three measured figures."""
        self.free_bytes = free_bytes
        self.total_bytes = total_bytes
        self.used_bytes = used_bytes

    @classmethod
    def measure(cls, path: Path) -> DiskSpace:
        """Measure one folder's filesystem, ``None`` figures when it cannot be read."""
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            return cls(free_bytes=None, total_bytes=None, used_bytes=None)
        return cls(
            free_bytes=usage.free,
            total_bytes=usage.total,
            used_bytes=usage.total - usage.free,
        )

    @property
    def percent_full(self) -> float | None:
        """How full the filesystem is, as a percentage; None when unmeasured."""
        if not self.total_bytes:
            return None
        return (self.used_bytes or 0) / self.total_bytes * 100.0


def _fmt(bytes_: int | None) -> str:
    """One human-readable byte count (``9.3 GB``), or ``unknown`` when None."""
    if bytes_ is None:
        return "unknown"
    value = float(bytes_)
    for unit in _UNITS:
        if value < _KIBI or unit == "TiB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= _KIBI
    return "unknown"


def free_text(space: DiskSpace) -> str:
    """A folder's free-space line: free bytes, then the full percentage."""
    full = space.percent_full
    if full is None:
        return "free space could not be measured"
    return f"{_fmt(space.free_bytes)} free, {full:.0f} % full"


__all__ = [
    "MIN_FREE_BYTES",
    "WARN_PERCENT",
    "DiskSpace",
    "free_text",
]
