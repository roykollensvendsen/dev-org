"""The pause the loop still stands on, read from the end of its trace (issue #5664).

The loop pauses itself when starting more work would be useless, and writes
``loop.paused`` with a reason. A resume, a stop or a new start ends the pause.
The trace passes 400 MB, so it is read backwards, only until the newest of
those events. That is why this answer is cheap enough for every view.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.schema import PAUSE_WORDS

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

PAUSED = "loop.paused"

#: The events that settle whether a pause stands. ``loop.stopped`` is left
#: out: a draining loop writes it long after a new loop has taken over.
_DECIDING = (PAUSED, "loop.resumed", "loop.stopping", "loop.started")

#: How much of the trace is read at a time, from its end.
_CHUNK_BYTES = 1_000_000


@dataclass(frozen=True)
class StandingPause:
    """A pause nothing has ended: since when, and why in plain words."""

    since: datetime | None
    cause: str


def standing_pause(trace: Path, loop_started: datetime | None = None) -> StandingPause | None:
    """The pause the loop stands on, or None when the newest one has ended.

    ``loop_started`` is when the loop that now runs took over. A loop that was
    killed writes no end to its pause, so a pause from before then is over.
    """
    try:
        newest = next(newest_first(trace, _DECIDING), None)
    except OSError:
        return None
    if newest is None or newest["event_type"] != PAUSED:
        return None
    since = moment(newest.get("occurred_at"))
    if since is not None and loop_started is not None and since < loop_started:
        return None
    return StandingPause(since=since, cause=_cause(newest.get("payload")))


def newest_first(trace: Path, kinds: tuple[str, ...]) -> Iterator[dict[str, object]]:
    """The trace's records of the given kinds, the newest first; a torn line is passed by."""
    names = [kind.encode() for kind in kinds]
    for line in _lines_from_the_end(trace):
        if not any(name in line for name in names):
            continue  # most lines: not worth decoding
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("event_type") in kinds:
            yield record


def _lines_from_the_end(trace: Path) -> Iterator[bytes]:
    """The lines of the trace, the last one first, read a chunk at a time."""
    with trace.open("rb") as handle:
        end = handle.seek(0, os.SEEK_END)
        cut = b""  # the start of a line whose beginning is in the chunk before
        while end > 0:
            start = max(0, end - _CHUNK_BYTES)
            handle.seek(start)
            cut, *whole = (handle.read(end - start) + cut).split(b"\n")
            yield from reversed(whole)
            end = start
        yield cut


def _cause(payload: object) -> str:
    """Why the loop paused, on one line: the known words, else what the pause itself says."""
    facts = payload if isinstance(payload, dict) else {}
    reason = str(facts.get("reason") or "the loop gave no reason")
    words = PAUSE_WORDS.get(reason) or facts.get("error") or facts.get("found") or reason
    return " ".join(str(words).split())


def moment(value: object) -> datetime | None:
    """The time a record carries, or None when it cannot be read."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


__all__ = ["StandingPause", "moment", "newest_first", "standing_pause"]
