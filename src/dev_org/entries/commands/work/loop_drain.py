"""What a loop asked to stop does as it starts draining (t-GH-1098, t-GH-1297).

A loop told to stop picks no new work: it names the issues it still finishes,
so a fresh loop on the new code fills the free lanes without taking one of
them, and it writes ``loop.draining`` on the trace with those issues.

The stop request is taken exactly once, when draining begins. A draining loop
used to remove the shared stop request again as it exited; by then that
request could be a newer one meant for the fresh loop beside it, which then
never saw its stop and kept picking on old code (17 Dec).
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from dev_org.core.board.loop import restart_handoff
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue

#: The trace event a loop writes when it stops picking and starts draining.
DRAINING_EVENT = "loop.draining"


class DrainHandOff:
    """The loop's ``on_draining`` hook: announce the running issues, take the stop once."""

    def __init__(
        self,
        emit: Callable[[str, dict[str, object]], None],
        consume_stop: Callable[[], None],
        announce: Callable[..., None] = restart_handoff.announce,
    ) -> None:
        """Bind the trace, the stop request's removal and the hand-off file."""
        self._emit, self._consume_stop, self._announce = emit, consume_stop, announce
        #: True once this loop has begun draining and taken its stop request.
        self.handed_off = False

    def __call__(self, issues: list[BoardIssue], lanes: Sequence[str] = ()) -> None:
        """Name the running issues and lanes; the first call also takes the stop and writes the event."""
        running = [issue.external_id for issue in issues]
        self._announce(running, lanes=list(lanes))
        if self.handed_off:
            return  # the end of draining: the entry above is cleared, nothing else
        self.handed_off = True
        self._consume_stop()
        self._emit(DRAINING_EVENT, {"pid": os.getpid(), "issues": running})


#: The trace events that end a delivery, whichever loop ran it (issue #2523).
ENDED_EVENTS = frozenset({"loop.delivered", "loop.failed"})
#: How much of the trace's tail is read: a draining loop's deliveries end within hours.
TRACE_TAIL_BYTES = 4_000_000


def _fold_ended(lines: Iterable[str], ended: dict[str, str]) -> None:
    """Note in ``ended`` each delivery end the lines record, issue to ISO time."""
    for line in lines:
        try:
            record = json.loads(line)
            if record["event_type"] in ENDED_EVENTS:
                ended[str(record["payload"]["external_id"])] = str(record["occurred_at"])
        except ValueError, KeyError, TypeError:
            continue


class EndedTally:
    """When each issue's delivery last ended, read once from the tail, then only new lines (issue #4015).

    The fresh loop asks the hand-off reader several times a look while an old
    loop drains; parsing the trace's last 4 MB each time made a look minutes
    late. The tail is parsed once; later reads fold in just the whole lines
    added since, so an end written during a look frees its lane at the next.
    A shorter file starts over from its tail; ``tail_reads`` counts those reads.
    """

    def __init__(self, trace: Path) -> None:
        """Bind the trace; nothing is read until the first question."""
        self.trace = trace
        self.tail_reads = 0
        self._offset: int | None = None
        self._ended: dict[str, str] = {}

    def __call__(self) -> dict[str, str]:
        """When each issue's delivery last ended on the trace; empty for an unreadable trace."""
        try:
            size = self.trace.stat().st_size
        except OSError:
            return dict(self._ended)
        if self._offset is None or size < self._offset:
            self._offset, self.tail_reads = max(0, size - TRACE_TAIL_BYTES), self.tail_reads + 1
            self._ended.clear()
        if size > self._offset:
            _fold_ended(self._new_lines(), self._ended)
        return dict(self._ended)

    def _new_lines(self) -> list[str]:
        try:
            with self.trace.open("rb") as handle:
                handle.seek(self._offset or 0)
                chunk = handle.read()
        except OSError:
            return []
        whole = chunk[: chunk.rfind(b"\n") + 1]  # a half-written last line waits for the next read
        self._offset = (self._offset or 0) + len(whole)
        return whole.decode("utf-8", errors="replace").splitlines()


def ended_on_trace(trace: Path) -> dict[str, str]:
    """When each issue's delivery last ended on the trace, issue to ISO time (issue #2523).

    The fresh loop hands this to the hand-off reader, so an issue a draining
    loop still lists but has finished holds no lane.
    """
    return EndedTally(trace)()


#: One tally per trace for the whole run, shared by every reader in a look (issue #4015).
_TALLIES: dict[Path, EndedTally] = {}


def trace_ended() -> dict[str, str]:
    """When each issue's delivery last ended on the loop's own trace, from the run's one tally."""
    trace = forms.config_dir() / "follow.jsonl"
    tally = _TALLIES.get(trace)
    if tally is None:
        tally = _TALLIES[trace] = EndedTally(trace)
    return tally()


__all__ = [
    "DRAINING_EVENT",
    "ENDED_EVENTS",
    "DrainHandOff",
    "EndedTally",
    "ended_on_trace",
    "trace_ended",
]
