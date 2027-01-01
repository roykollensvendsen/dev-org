"""The trace records a watched overview must remember between its rounds (issue #5614).

``dev-org status --watch`` reads only what the trace gained since its last
round. A pause or a stall written before that still stands, so a round that
forgot it counted less in line 1 than ``dev-org status`` does. This keeps the
few kinds of record the overview counts and names, and lets the rest go, so a
long trace is not held in memory.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.foundation.state.trace_records.trace import RawTraceTail

#: The loop's own records the overview reads: its pauses, what ends them, and refused deliveries.
_LOOP_KINDS = frozenset({"loop.paused", "loop.resumed", "loop.started", "loop.stopping", "loop.failed"})

#: Every stall, relief and idle record starts with this.
_FLOW_PREFIX = "flow."


class StandingTrace:
    """What a trace says that still counts, read a little at a time."""

    def __init__(self, tail: RawTraceTail) -> None:
        """Follow ``tail``; nothing is read before the first ``read``."""
        self._tail = tail
        self._kept: list[dict[str, object]] = []

    def read(self) -> list[dict[str, object]]:
        """Every record so far that the overview counts, the new ones last."""
        self._kept.extend(record for record in self._tail.read() if _counts(record))
        return self._kept


def _counts(record: dict[str, object]) -> bool:
    """Whether the overview reads this kind of record."""
    kind = str(record.get("event_type") or record.get("type") or "")
    return kind in _LOOP_KINDS or kind.startswith(_FLOW_PREFIX)
