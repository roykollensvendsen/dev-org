"""Measure the process's memory around one loop step, and name a step that makes it jump (issue #6812).

The loop once rose from 1.4 GB to 3.5 GB for a minute, and nobody could see
which step did it. Each timed step reads the resident memory before and after
it; the two numbers go into the step's own timing record as ``rss_mb_before``
and ``rss_mb_after``, and a rise of more than :data:`JUMP_MB` also writes
``loop.memory_jump`` with the step's name and the rise.
"""

from __future__ import annotations

import resource
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    #: The loop's event sink: an event type and its payload.
    Sink = Callable[[str, dict[str, object]], None]

#: A step whose memory rises by more than this many megabytes is named.
JUMP_MB = 500.0

_STATUS = Path("/proc/self/status")


def rss_mb(status: Path = _STATUS) -> float | None:
    """The process's resident memory now, in megabytes; None when it cannot be read.

    Linux gives the current size in ``/proc/self/status``. Elsewhere only the
    peak is known, which still shows a rise but never a fall.
    """
    try:
        for line in status.read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError, ValueError, IndexError:
        pass
    return _peak_mb()


def _peak_mb() -> float | None:
    """The process's largest resident memory so far, in megabytes, where the platform gives it."""
    try:
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except OSError, ValueError:
        return None
    per_mb = 1024 * 1024 if sys.platform == "darwin" else 1024  # macOS counts bytes, Linux kilobytes
    return round(peak / per_mb, 1)


def after_step(
    step: str, before: float | None, emit: Sink, rss: Callable[[], float | None] = rss_mb
) -> dict[str, object]:
    """The memory fields for ``step``'s timing record; a jump also writes ``loop.memory_jump``."""
    after = rss()
    fields: dict[str, object] = {"rss_mb_before": before, "rss_mb_after": after}
    if before is not None and after is not None and after - before > JUMP_MB:
        emit("loop.memory_jump", {"step": step, "rise_mb": round(after - before, 1), **fields})
    return fields


def watched[T](step: str, run: Callable[..., T], emit: Sink) -> Callable[..., T]:
    """``run``, with a ``loop.memory_jump`` written when it raises memory by more than :data:`JUMP_MB`.

    For a part of a step whose timing record is the larger step's: the part
    is named only when it is the one that jumped.
    """

    def _watched(*args: object, **kwargs: object) -> T:
        before = rss_mb()
        try:
            return run(*args, **kwargs)
        finally:
            after_step(step, before, emit)

    return _watched
