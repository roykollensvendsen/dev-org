"""Count how many deliveries this machine can hold at once (issue #352).

Each delivery runs the test suite in parallel, keeps its own working copy
and fills the temporary folder. This module measures the machine's cores,
free memory and free disk against a named minimum per delivery, and hands
the core only the resulting :class:`~dev_org.runtime.places.Places`. How the
machine is read stays here, outside ``core/`` (ADR-DEV-012).
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.runtime.places import Places, parse_limits

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence, Sized

    from dev_org.runtime.places import Limits

#: Cores one delivery needs (the ``cores_per_delivery`` default). It was 4, which
#: held a 12-core machine to 3 lanes while the engines mostly waited (issue #1479);
#: 2 still held a 2-core machine to 1 lane, below ``running_at_once`` (issue #1563).
TEST_WORKERS_PER_DELIVERY = 1
#: Free memory one delivery needs, in bytes (the ``memory_per_delivery`` default).
MIN_MEMORY_PER_DELIVERY = 4 * 1024**3
#: Free disk one delivery needs under the working-copy folder (``disk_per_delivery``):
#: a working copy measures about 12 MiB, so 1 GiB keeps a wide margin (issue #1102).
MIN_DISK_PER_DELIVERY = 1024**3
#: Free disk one delivery needs under the temporary folder (``temp_per_delivery``):
#: one full test run leaves well under 1 GiB there, so 2 GiB keeps a margin (issue #1102).
MIN_TEMP_PER_DELIVERY = 2 * 1024**3

_GIB = 1024**3


@dataclass(frozen=True)
class Machine:
    """What was read off the machine: cores, free memory and free disk per folder."""

    cores: int
    free_memory: int
    free_disk: dict[str, int]


@dataclass(frozen=True)
class Minimums:
    """The room one delivery needs of each resource, in bytes (issue #1102).

    ``disk`` maps a folder to its minimum; a folder it does not name needs
    ``other_disk``. The figures come from ``[limits]`` (see :func:`minimums_from`).
    """

    memory: int = MIN_MEMORY_PER_DELIVERY
    disk: dict[str, int] = field(default_factory=dict)
    other_disk: int = MIN_DISK_PER_DELIVERY
    cores: int = TEST_WORKERS_PER_DELIVERY

    def disk_for(self, folder: str) -> int:
        """The minimum free disk one delivery needs under ``folder``."""
        return self.disk.get(folder, self.other_disk)


def minimums_from(limits: Limits, work_folder: Path, temp_folder: Path) -> Minimums:
    """The minimums the operator's ``[limits]`` set for the working-copy and temporary folders."""
    disk = {str(work_folder): limits.disk_per_delivery, str(temp_folder): limits.temp_per_delivery}
    return Minimums(
        memory=limits.memory_per_delivery,
        disk=disk,
        other_disk=limits.disk_per_delivery,
        cores=limits.cores_per_delivery,
    )


def _gib(size: int) -> str:
    return f"{size / _GIB:.1f} GiB"


def count_places(machine: Machine, minimums: Minimums | None = None, *, in_flight: int = 0) -> Places:
    """Count the places each resource allows and keep the smallest.

    Free memory and disk are measured while ``in_flight`` deliveries already
    use some of them, so each in-flight delivery's minimum is added back
    before dividing: a running delivery is not counted against itself twice.
    Cores are a total, not a free figure, so nothing is added back to them.
    """
    need = minimums or Minimums()
    memory = machine.free_memory + in_flight * need.memory
    counts: list[tuple[int, str, str]] = [
        (machine.cores // need.cores, "cores", f"{machine.cores} cores"),
        (memory // need.memory, "memory", _gib(machine.free_memory)),
    ]
    counts.extend(
        (
            (free + in_flight * need.disk_for(folder)) // need.disk_for(folder),
            f"disk under {folder}",
            _gib(free),
        )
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


#: What a rented machine is asked, so its room is read as the hub reads its own (issue #2575).
MEASURE_ARGV = ("sh", "-c", "nproc && grep MemAvailable /proc/meminfo && df -Pk / | tail -n 1")
#: The lines that answer takes, and where ``df -P`` puts the free kilobytes.
_MEASURE_LINES = 3
_DF_AVAILABLE = 3


def parse_machine(answer: str) -> Machine:
    """The machine :data:`MEASURE_ARGV` described; an answer it cannot read is a ``ValueError``.

    A rented machine that cannot be read holds nothing: unlike the hub, it
    costs money, so its room is never guessed.
    """
    lines = [line.split() for line in answer.strip().splitlines()]
    if len(lines) != _MEASURE_LINES:
        msg = f"a machine's measurement has {_MEASURE_LINES} lines, not {len(lines)}"
        raise ValueError(msg)
    (cores, *_), memory, disk = lines
    try:
        free = {"/": int(disk[_DF_AVAILABLE]) * 1024}
        return Machine(cores=int(cores), free_memory=int(memory[1]) * 1024, free_disk=free)
    except IndexError as error:
        msg = "a machine's measurement names no free memory or disk"
        raise ValueError(msg) from error


class InFlight:
    """Counts the deliveries running now, by wrapping the loop's deliver call (issue #1102)."""

    def __init__(self) -> None:
        """Start with nothing in flight."""
        self._lock = threading.Lock()
        self._count = 0

    def count(self) -> int:
        """How many wrapped deliveries run now."""
        with self._lock:
            return self._count

    def wrap[T, R](self, deliver: Callable[[T], R]) -> Callable[[T], R]:
        """``deliver`` counted as in flight from its start to its end."""

        def counted(item: T) -> R:
            with self._lock:
                self._count += 1
            try:
                return deliver(item)
            finally:
                with self._lock:
                    self._count -= 1

        return counted


def with_draining(own: Callable[[], int], draining: Callable[[], Sized]) -> Callable[[], int]:
    """The deliveries using the machine now: this loop's own and a draining loop's (issue #2550).

    After a restart the draining loop's deliveries still use memory and disk,
    so their room is added back too, or the fresh loop counts them twice.
    """
    return lambda: own() + len(draining())


def machine_places(
    work_folder: Path, limits: Limits | None = None, in_flight: Callable[[], int] = lambda: 0
) -> Callable[[], Places]:
    """A measuring hook for the loop: count the places under the working-copy and temporary folders.

    ``limits`` gives the minimums per delivery (their defaults when None);
    ``in_flight`` says how many deliveries run now, so their room is added back.
    """
    temp_folder = Path(tempfile.gettempdir())
    folders = [work_folder, temp_folder]
    minimums = minimums_from(limits or parse_limits(""), work_folder, temp_folder)
    return lambda: count_places(read_machine(folders), minimums, in_flight=in_flight())
