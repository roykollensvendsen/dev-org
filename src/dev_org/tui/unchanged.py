"""Keep the world the view last built while nothing it is built from has changed (issue #4455).

Building the world from a full day of the loop's trace took 3.6 s of processor
time, and the open view did it every two seconds even when no new line had
arrived: two thirds of a core, all day. The refresh now builds it again only
when the trace, the held pull requests or the open stalls changed, or when the
last build is old enough that its ages need moving on. While the trace grows
all the time, a build waits until the last one's cost is a small share of the
time since.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, NamedTuple

from dev_org.tui import real_world

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.tui.world import World

#: How long a world built from an unchanged trace is shown before its ages are counted anew.
REBUILD_AFTER = timedelta(minutes=2)

#: New trace lines wait this many times the processor time the last build took, so a
#: loop that writes a line a second costs the view a tenth of a core and no more.
PACE = 10

Rows = list[dict[str, object]]


def _now() -> datetime:
    return datetime.now().astimezone()


class _Built(NamedTuple):
    """The last world built: what it was built from, when, and the soonest new lines rebuild it."""

    records: tuple[int, object]
    waiting: tuple[Rows, Rows]
    at: datetime
    rested_at: datetime
    world: World


@dataclass
class ReusedWorld:
    """A refresh that reads every time but builds the world only when what it read changed.

    ``build`` makes the world from the follow document, the held pull requests
    and the open stalls at a moment; ``read``, ``held`` and ``stalls`` read them.
    ``spent`` is the processor time this thread has used, in seconds.
    """

    read: Callable[[datetime], dict[str, object]]
    build: Callable[[dict[str, object], datetime, Rows, Rows], World]
    held: Callable[[], Rows] = list
    stalls: Callable[[datetime], Rows] = lambda _moment: []
    clock: Callable[[], datetime] = _now
    spent: Callable[[], float] = time.thread_time
    rebuild_after: timedelta = REBUILD_AFTER
    builds: int = 0
    _last: _Built | None = field(default=None, repr=False)

    def __call__(self) -> World:
        """The world at this moment: the last one, its clock moved on, while it still holds."""
        moment = self.clock()
        document = self.read(moment)
        held, stalls = self.held(), self.stalls(moment)
        records, waiting = _records_key(document), (held, _ageless(stalls))
        last = self._last
        if last is not None and self._holds(last, moment, records, waiting):
            last.world.clock = real_world.clock_at(moment)
            return last.world
        before = self.spent()
        world = self.build(document, moment, held, stalls)
        rest = timedelta(seconds=PACE * (self.spent() - before))
        self.builds += 1
        self._last = _Built(records, waiting, moment, moment + rest, world)
        return world

    def _holds(
        self, last: _Built, moment: datetime, records: tuple[int, object], waiting: tuple[Rows, Rows]
    ) -> bool:
        """Whether the last world can be shown again; what waits on the owner is never kept back."""
        if waiting != last.waiting or moment - last.at >= self.rebuild_after:
            return False
        return records == last.records or moment < last.rested_at


def _ageless(stalls: Rows) -> Rows:
    """The stalls without their age, which moves on every minute with nothing else changed."""
    return [{key: value for key, value in stall.items() if key != "age_minutes"} for stall in stalls]


def _records_key(document: dict[str, object]) -> tuple[int, object]:
    """What tells one read of the trace from the next: how many records, and the last of them.

    The trace only grows, so the same count and the same last record mean no new line.
    """
    records = document.get("records")
    return (len(records), records[-1]) if isinstance(records, list) and records else (0, None)
