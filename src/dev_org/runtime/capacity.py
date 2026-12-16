"""Count how many deliveries this machine can hold at once (issue #352).

Each delivery runs the test suite in parallel, keeps its own working copy
and fills the temporary folder. This module measures the machine's cores,
free memory and free disk against a named minimum per delivery, and hands
the core only the resulting :class:`~dev_org.core.limits.Places`. How the
machine is read stays here, outside ``core/`` (ADR-DEV-012).
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.limits import Places

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: Test workers one delivery runs in parallel; a delivery needs that many cores.
TEST_WORKERS_PER_DELIVERY = 4
#: Free memory one delivery needs, in bytes.
MIN_MEMORY_PER_DELIVERY = 4 * 1024**3
#: Free disk one delivery needs under each working-copy and temporary folder, in bytes.
MIN_DISK_PER_DELIVERY = 5 * 1024**3

_GIB = 1024**3


@dataclass(frozen=True)
class Machine:
    """What was read off the machine: cores, free memory and free disk per folder."""

    cores: int
    free_memory: int
    free_disk: dict[str, int]


def _gib(size: int) -> str:
    return f"{size / _GIB:.1f} GiB"


def count_places(machine: Machine) -> Places:
    """Count the places each resource allows and keep the smallest."""
    counts: list[tuple[int, str, str]] = [
        (machine.cores // TEST_WORKERS_PER_DELIVERY, "cores", f"{machine.cores} cores"),
        (machine.free_memory // MIN_MEMORY_PER_DELIVERY, "memory", _gib(machine.free_memory)),
    ]
    counts.extend(
        (free // MIN_DISK_PER_DELIVERY, f"disk under {folder}", _gib(free))
        for folder, free in machine.free_disk.items()
    )
    count, short, free = min(counts, key=lambda item: item[0])
    return Places(count=count, short=short, free=free)


def _free_memory() -> int:
    """MemAvailable from ``/proc/meminfo``; a machine without it counts as unmeasured."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except OSError, ValueError, IndexError:
        pass
    return MIN_MEMORY_PER_DELIVERY * 1024


def _cores() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # not every platform offers affinity
        return os.cpu_count() or 1


def read_machine(folders: Sequence[Path]) -> Machine:
    """Read the real machine: cores, available memory and free disk under ``folders``."""
    free_disk: dict[str, int] = {}
    for folder in folders:
        probe = folder
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        free_disk[str(folder)] = shutil.disk_usage(probe).free
    return Machine(cores=_cores(), free_memory=_free_memory(), free_disk=free_disk)


def machine_places(work_folder: Path) -> Callable[[], Places]:
    """A measuring hook for the loop: count the places under the working-copy and temporary folders."""
    folders = [work_folder, Path(tempfile.gettempdir())]
    return lambda: count_places(read_machine(folders))
