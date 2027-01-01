"""Record the sum of what stopped work once a day, as ``flow.losses`` (issue #4500).

:class:`DailyLosses` runs :func:`losses.losses` over the trace once per UTC
day and writes one :data:`RECORDED` record holding the sum. A day that the
trace or this watch's memory already holds is not written again.
:func:`read_records` reads only the lines the sum needs from the long trace.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.observe.flow.flow import losses as flow_losses

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path

#: What the daily sum records.
RECORDED = "flow.losses"

#: How often the watch looks whether today's sum is written.
EVERY = timedelta(hours=1)

_EVENT = re.compile(r'"event_type": ?"([a-z_.]+)"')
#: The check of a fix's effect (``fix_effect.py``); named here, as that module reads this one's records.
FIX_CHECKED = "flow.fix_checked"

#: The hand-back is kept so it can cancel the failed-again note it answers (issue #6187).
_WANTED = (*flow_losses.RESUMED, flow_losses.ENGINE_CHOSEN, flow_losses.HANDBACK, RECORDED, FIX_CHECKED)


def _wanted(event: str) -> bool:
    return event in _WANTED or flow_losses.is_stop(event)


def read_records(trace: Path) -> list[dict[str, object]]:
    """The trace records the sum reads; an unreadable trace is empty."""
    found: list[dict[str, object]] = []
    try:
        with trace.open(encoding="utf-8") as handle:
            for line in handle:
                named = _EVENT.search(line)
                if named is None or not _wanted(named.group(1)):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                found += [record] if isinstance(record, dict) else []
    except OSError:
        return []
    return found


def recorded_days(records: Sequence[Mapping[str, object]]) -> set[str]:
    """The days a :data:`RECORDED` record already covers."""
    payloads = (r.get("payload") for r in records if r.get("event_type") == RECORDED)
    return {str(p.get("day")) for p in payloads if isinstance(p, dict)}


class DailyLosses:
    """Once a day: one ``flow.losses`` record with the last 14 days' stops by cause."""

    def __init__(
        self,
        read: Callable[[], list[dict[str, object]]],
        emit: Callable[[str, dict[str, object]], None],
        open_issues: Callable[[], Collection[str] | None] = lambda: None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        every: timedelta = EVERY,
    ) -> None:
        """Bind the watch to the trace, the event sink, the board's open issues and the clock."""
        self._read = read
        self._emit = emit
        self._open = open_issues
        self._now = now
        self._every = every
        self._due = now()
        self._done: set[str] = set()

    def step(self) -> bool:
        """Write today's sum when due and not yet written; say whether it was written."""
        now = self._now()
        if now < self._due:
            return False
        self._due = now + self._every
        day = now.astimezone(UTC).date().isoformat()
        if day in self._done:
            return False
        records = self._read()
        self._done.add(day)
        if day in recorded_days(records):
            return False
        summed = flow_losses.losses(records, now, self._open())
        self._emit(RECORDED, {"day": day, **summed.as_dict()})
        return True


__all__ = ["EVERY", "RECORDED", "DailyLosses", "read_records", "recorded_days"]
