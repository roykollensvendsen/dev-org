"""The flow watch names a quality history that has fallen behind main (issue #3748).

The Quality tab's trend charts read one record per main commit. When the
refresh after each merge stops appending, the charts freeze without a word;
this watch says so once per stale record, with the fix.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event the watch writes once for each stale newest record.
STALE = "flow.quality_history_stale"
#: How old the newest record may be before the history counts as stale.
STALE_AFTER = timedelta(hours=2)
#: What the owner runs when the refresh does not catch up by itself.
FIX = "the refresh after the next merge appends main, or run: dev-org quality --backfill --days N"


def moment(raw: object) -> datetime | None:
    """``raw`` as an aware time; None when it is not an ISO time."""
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def staleness(
    newest: dict[str, object] | None, merges: list[datetime], now: datetime
) -> dict[str, object] | None:
    """What makes the history stale: newest record over two hours old and a merge after it; else None."""
    when = moment(newest.get("measured_at")) if newest else None
    if newest is None or when is None or now - when <= STALE_AFTER:
        return None
    behind = sum(1 for merge in merges if merge > when)
    if behind < 1:
        return None
    return {
        "commit": str(newest.get("commit", "")),
        "measured_at": when.isoformat(),
        "merges_behind": behind,
        "fix": FIX,
    }


@dataclass
class StaleQualityWatch:
    """Once per cycle: name a stale quality history on the trace, once per newest record."""

    newest: Callable[[], dict[str, object] | None]
    merges: Callable[[], list[datetime]]
    emit: Callable[[str, dict[str, object]], None]
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    named: set[str] = field(default_factory=set)

    def step(self) -> dict[str, object] | None:
        """The staleness found this cycle, written to the trace the first time it is seen."""
        found = staleness(self.newest(), self.merges(), self.clock())
        if found is not None and str(found["commit"]) not in self.named:
            self.named.add(str(found["commit"]))
            self.emit(STALE, found)
        return found
