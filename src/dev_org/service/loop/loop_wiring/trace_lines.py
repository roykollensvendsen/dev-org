"""Read the loop's trace a piece at a time, only where the file grew.

The trace is several hundred MB and the merge pass runs every two minutes, so
the readers of the stall watch's facts each keep how far they have read.
Unlike the tails in ``dev_org.foundation.state.trace_records``, a trace that cannot be read
raises, so no reader takes a failed read for a trace with nothing in it.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path


class TraceLines:
    """The whole lines one trace gained since they were last asked for."""

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`new` goes through the whole file once."""
        self.path = path
        self._offset = 0

    def new(self, restarted: Callable[[], object] = lambda: None) -> Iterator[bytes]:
        """Each line added since the last read; raises OSError when the trace is unreadable.

        ``restarted`` is called first when the file was rotated or cut short,
        since it is then read again from its start.
        """
        with self.path.open("rb") as handle:
            if os.fstat(handle.fileno()).st_size < self._offset:
                self._offset = 0
                restarted()
            handle.seek(self._offset)
            for line in handle:
                if not line.endswith(b"\n"):
                    break  # still being written: the next read takes it whole
                self._offset += len(line)
                yield line


__all__ = ["TraceLines"]
