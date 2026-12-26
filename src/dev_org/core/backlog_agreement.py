"""Count the whole days the backlog copy has matched GitHub (issue #4296).

Step 3 of epic #4283 waits until the comparison of issue #4287 has found no
difference for some days in a row. This module reads those ``backlog.differs``
records from the trace and counts the run of clean Oslo days up to today. A
day with no look at all breaks the run, so a stopped loop never reads as
agreement.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from pathlib import Path

OSLO = ZoneInfo("Europe/Oslo")
#: The comparison record of issue #4287. Named here rather than imported, so the
#: comparison stays free to change; a test holds the two names equal.
DIFFERS = "backlog.differs"

__all__ = [
    "DIFFERS",
    "Agreement",
    "agreement",
    "agreement_document",
    "agreement_from_trace",
    "agreement_line",
]


@dataclass(frozen=True)
class Agreement:
    """The run of matching days, the day that broke it and why, and the last difference."""

    days: int
    broken_on: date | None
    broken_by: str | None
    last_issue: str | None
    last_fields: tuple[str, ...]
    last_at: datetime | None


def _moment(record: dict[str, object]) -> datetime | None:
    raw = record.get("occurred_at")
    if not isinstance(raw, str):
        return None
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=OSLO)


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _looks(records: list[dict[str, object]]) -> list[tuple[datetime, dict[str, object]]]:
    found = []
    for record in records:
        moment = _moment(record) if record.get("event_type") == DIFFERS else None
        if moment is not None:
            found.append((moment, _payload(record)))
    return sorted(found, key=lambda look: look[0])


def _differs(payload: dict[str, object]) -> bool:
    return "issue" in payload


def _day_states(looks: list[tuple[datetime, dict[str, object]]]) -> dict[date, bool]:
    """Each Oslo day with a look, and whether every look that day matched."""
    states: dict[date, bool] = {}
    for moment, payload in looks:
        day = moment.astimezone(OSLO).date()
        states[day] = states.get(day, True) and not _differs(payload)
    return states


def _run(states: dict[date, bool], today: date) -> tuple[int, date | None, str | None]:
    if not states:
        return 0, None, None
    day, days = today, 0
    while day >= min(states):
        if day not in states:
            return days, day, "no look"
        if not states[day]:
            return days, day, "difference"
        days, day = days + 1, day - timedelta(days=1)
    return days, None, None


def agreement(records: list[dict[str, object]], now: datetime) -> Agreement:
    """The whole Oslo days in a row, up to today, in which every look matched."""
    looks = _looks(records)
    days, broken_on, broken_by = _run(_day_states(looks), now.astimezone(OSLO).date())
    last = next((look for look in reversed(looks) if _differs(look[1])), None)
    if last is None:
        return Agreement(days, broken_on, broken_by, None, (), None)
    fields = last[1].get("fields")
    named = tuple(str(name) for name in fields) if isinstance(fields, list) else ()
    return Agreement(days, broken_on, broken_by, str(last[1]["issue"]), named, last[0])


def agreement_from_trace(trace: Path, now: datetime) -> Agreement:
    """The run of matching days from the loop's trace; a missing trace has no looks.

    The trace is large and nearly all other records, so only a line that names
    the comparison is parsed.
    """
    try:
        with trace.open(encoding="utf-8", errors="replace") as lines:
            named = [line for line in lines if DIFFERS in line]
    except OSError:
        return agreement([], now)
    return agreement([record for record in map(_parsed, named) if record is not None], now)


def _parsed(line: str) -> dict[str, object] | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def agreement_line(found: Agreement) -> str:
    """The one status line: the run of matching days and the last difference."""
    head = f"BACKLOG COPY  matched GitHub {found.days} day(s) in a row"
    if found.broken_by == "no look":
        head += f"; no look on {found.broken_on}"
    if found.last_issue is None:
        return f"{head}; no difference seen"
    fields = ", ".join(found.last_fields) or "unknown field"
    when = found.last_at.astimezone(OSLO).strftime("%d.%m %H.%M") if found.last_at else "?"
    return f"{head}; last difference #{found.last_issue} ({fields}) at {when}"


def agreement_document(found: Agreement) -> dict[str, object]:
    """The same facts as the ``backlog_agreement`` part of the status document."""
    last = None
    if found.last_issue is not None:
        at = found.last_at.isoformat() if found.last_at else None
        last = {"issue": found.last_issue, "fields": list(found.last_fields), "at": at}
    broken = str(found.broken_on) if found.broken_on else None
    return {"days": found.days, "broken_on": broken, "broken_by": found.broken_by, "last_difference": last}
