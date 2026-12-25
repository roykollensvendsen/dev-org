"""Keep the world the view last built while nothing it is built from has changed (issue #4455).

Building the world from the loop's whole trace took 2.7 s of processor time on
the rig's 450 000 records, and the open view did it every two seconds even
when no new line had arrived: two thirds of a core, all day. The refresh now
builds it again only when the trace, the held pull requests or the open stalls
changed, or when the last build is old enough that its ages need moving on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.tui import model

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.tui.world import World

#: How long a world built from an unchanged trace is shown before its ages are counted anew.
REBUILD_AFTER = timedelta(minutes=2)

Rows = list[dict[str, object]]


def _now() -> datetime:
    return datetime.now().astimezone()


@dataclass
class ReusedWorld:
    """A refresh that reads every time but builds the world only when what it read changed.

    ``build`` makes the world from the follow document, the held pull requests
    and the open stalls at a moment; ``read``, ``held`` and ``stalls`` read them.
    """

    read: Callable[[datetime], dict[str, object]]
    build: Callable[[dict[str, object], datetime, Rows, Rows], World]
    held: Callable[[], Rows] = list
    stalls: Callable[[datetime], Rows] = lambda _moment: []
    clock: Callable[[], datetime] = _now
    rebuild_after: timedelta = REBUILD_AFTER
    builds: int = 0
    _last: tuple[object, datetime, World] | None = field(default=None, repr=False)

    def __call__(self) -> World:
        """The world at this moment: the last one while nothing it came from changed."""
        moment = self.clock()
        document = self.read(moment)
        held, stalls = self.held(), self.stalls(moment)
        key = (_records_key(document), held, stalls)
        if self._last is not None:
            last_key, built_at, world = self._last
            if last_key == key and moment - built_at < self.rebuild_after:
                return world
        world = self.build(document, moment, held, stalls)
        self.builds += 1
        self._last = (key, moment, world)
        return world


def _records_key(document: dict[str, object]) -> tuple[int, object]:
    """What tells one read of the trace from the next: how many records, and the last of them.

    The trace only grows, so the same count and the same last record mean no new line.
    """
    records = model.as_list(document.get("records"))
    return len(records), records[-1] if records else None
