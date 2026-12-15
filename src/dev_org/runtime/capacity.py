"""Measure what a machine can hold: cores, free memory, and free disk.

The loop's capacity (t-GH-352) is the places the machine has — its cores, its
free memory, and the free disk under the working-copy and temporary folders,
each divided by what one delivery needs. Measuring the machine is a concrete,
outside-world step, so it lives here in ``runtime/`` (ADR-DEV-011: concrete
adapters and measurement belong outside ``core/``, not in it); the core
receives only the counts it chooses over, as a
:class:`~dev_org.core.limits.MachineResources`.

``measure`` is deliberately small and dependency-free: it reads the CPU count
and the two folders' free space with the standard library, so a delivery on
any of the loop's rented machines can state its capacity without linking a
vendor library. ``free_memory_bytes`` is read from ``/proc/meminfo`` when it
exists and is not available through a smaller call; on a platform without it
the machine's physical memory is used as its own bound, which a config that
asks for more than the machine has still caps correctly.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from dev_org.core.limits import MachineResources

#: The ``/proc/meminfo`` key whose value is the free memory in kilobytes.
_MEMINFO_FREE = "MemFree"

#: A ``/proc/meminfo`` value line has at least a key, a value and its unit.
_MEMINFO_MIN_PARTS = 2

#: Kilobytes in ``/proc/meminfo`` to bytes; the line reads ``N kB``.
_KILOBYTES = 1024


def measure(*, work_dir: str | os.PathLike[str], tmp_dir: str | os.PathLike[str]) -> MachineResources:
    """The machine's cores and the free memory and disk under its folders.

    ``work_dir`` is the folder the loop keeps its working copies in and
    ``tmp_dir`` the temporary folder its checks write to (``/tmp``); the
    free disk is the smaller of the two mounts' free space, because one
    delivery fills both. ``cores`` is the processors the loop can spread
    test workers across, ``free_memory_bytes`` the free memory today, and
    ``free_disk_bytes`` the free space on the tighter of the two folders.
    A folder that cannot be read reports its free space as zero rather than
    claiming room it does not have, so a machine that is actually full never
    starts a delivery that will fail.
    """
    cores = os.cpu_count() or 1
    free_memory = _free_memory_bytes()
    work_free = _free_bytes(work_dir)
    tmp_free = _free_bytes(tmp_dir)
    free_disk = min(work_free, tmp_free)
    return MachineResources(cores=cores, free_memory_bytes=free_memory, free_disk_bytes=free_disk)


def _free_memory_bytes() -> int:
    """The free memory in bytes: ``/proc/meminfo`` when present, else the total.

    A live machine's free memory is read from ``/proc/meminfo``; a platform
    without it (or a worker with no readable proc) falls back to the total
    physical memory reported by the system, which is a safe upper bound a
    config that over-requests still caps. Memory that cannot be read at all
    reports zero, matching the disk rule: unreadable counts as no room.
    """
    try:
        with Path("/proc/meminfo").open(encoding="utf-8") as handle:
            for line in handle:
                if line.startswith(f"{_MEMINFO_FREE}:"):
                    parts = line.split()
                    if len(parts) >= _MEMINFO_MIN_PARTS and parts[1].isdigit():
                        return int(parts[1]) * _KILOBYTES
    except FileNotFoundError:
        pass
    except OSError:
        pass
    total = os.sysconf("SC_PHYS_PAGES") if hasattr(os, "sysconf") else None
    page = os.sysconf("SC_PAGE_SIZE") if hasattr(os, "sysconf") else None
    if total is not None and page is not None:
        return int(total) * int(page)
    return 0


def _free_bytes(folder: str | os.PathLike[str]) -> int:
    """The free bytes on the mount that holds ``folder``, or zero when unreadable.

    ``shutil.disk_usage`` reports the free space on the filesystem the path
    falls on; an unreadable or non-existent folder reports zero free bytes, so
    the machine never claims room on a mount it cannot inspect.
    """
    try:
        usage = shutil.disk_usage(Path(folder))
    except OSError:
        return 0
    return int(usage.free)


__all__ = ["measure"]
