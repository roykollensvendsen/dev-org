"""Read which machines dev-org has a record of renting, from the loop's trace (issue #6662).

A delivery writes its ``place.rented`` row before it makes the machine, so a
machine with no such row is one dev-org lost track of. An unreadable trace
raises: it must never read as no machine having a record.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.foundation.state.trace_records.rented_rows import RENTED
from dev_org.service.loop.loop_wiring.trace_lines import TraceLines

if TYPE_CHECKING:
    from pathlib import Path

#: What a rental's line holds, so no other line of the long trace is parsed.
_MARK = f'"{RENTED}"'.encode()


class RentedNames:
    """Every machine the trace says was rented; a name once read is kept if the trace is cut short."""

    def __init__(self, path: Path) -> None:
        """Nothing read yet; the first :meth:`at` goes through the whole trace once."""
        self._lines = TraceLines(path)
        self._names: dict[str, set[str]] = {}

    def at(self, place: str) -> set[str]:
        """The names rented at ``place`` so far; raises OSError when the trace is unreadable."""
        for line in self._lines.new():
            if _MARK in line:
                self._take(line)
        return self._names.get(place, set())

    def _take(self, line: bytes) -> None:
        """Note the machine one trace line names, if it is a rental."""
        try:
            record = json.loads(line)
            kind, payload = record["event_type"], record["payload"]
            place, machine = str(payload["place"]), str(payload["machine"])
        except ValueError, LookupError, TypeError:
            return  # a broken line names no machine
        if kind == RENTED:
            self._names.setdefault(place, set()).add(machine)


__all__ = ["RentedNames"]
