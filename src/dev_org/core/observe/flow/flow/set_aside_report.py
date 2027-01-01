"""The work set aside, grouped by cause, and its daily count (issue #4498).

An issue the machinery gave up on is set aside (issue #4496): it keeps
``stopped`` and asks the owner nothing. :func:`report` lists those issues by
cause from the trace and the board, so they do not disappear.
:class:`DailySetAside` writes :data:`RECORDED` once a UTC day with the count
per cause, what came back, and the change since the day before. When the
count has grown three days in a row it writes one :data:`GROWING` with a
lesson for the commonest cause; the caller files it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.model.names.labels import STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.model.board.board import BoardIssue

#: The records ``core/set_aside.py`` names; a test holds the two names equal.
SET_ASIDE_EVENT = "backlog.set_aside"
CAME_BACK_EVENT = "backlog.set_aside_returned"
#: What the daily count records.
RECORDED = "flow.set_aside"
#: What a count grown three days in a row records, with its lesson.
GROWING = "flow.set_aside_growing"
#: The trace kinds the report and the count read.
EVENTS = (SET_ASIDE_EVENT, CAME_BACK_EVENT, RECORDED)
#: How many days in a row the count must grow before a lesson.
DAYS = 3
#: How often the watch looks whether today's count is written.
EVERY = timedelta(hours=1)

Record = dict[str, object]


@dataclass(frozen=True)
class AsideEntry:
    """One issue set aside, as the report names it."""

    number: str
    title: str
    cause: str
    since: datetime | None
    waits_for: str = ""

    def age_days(self, now: datetime) -> float:
        """How many days the issue has been set aside; 0 when the moment is unknown."""
        return 0.0 if self.since is None else max(0.0, (now - self.since).total_seconds() / 86400)

    def brings_back(self) -> str:
        """What brings the issue back by itself or by hand."""
        waits = f", issue #{self.waits_for} closing" if self.waits_for else ""
        return f"its text changing{waits}, or somebody removing `{STOPPED_LABEL}`"

    def as_dict(self, now: datetime) -> dict[str, object]:
        """The entry as JSON."""
        return {
            "number": self.number,
            "title": self.title,
            "days": round(self.age_days(now), 1),
            "brings_back": self.brings_back(),
        }


def _number(external_id: object) -> str:
    return str(external_id).removeprefix("GH-").removeprefix("#")


def _moment(value: object) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _payload(record: Mapping[str, object]) -> Mapping[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _newest_asides(records: Sequence[Mapping[str, object]]) -> dict[str, Mapping[str, object]]:
    """Per issue number, the newest set-aside record not followed by a return."""
    newest: dict[str, Mapping[str, object]] = {}
    for record in records:
        kind = record.get("event_type")
        number = _number(_payload(record).get("external_id", ""))
        if kind == SET_ASIDE_EVENT:
            newest[number] = record
        elif kind == CAME_BACK_EVENT:
            newest.pop(number, None)
    return newest


def entries(records: Sequence[Mapping[str, object]], issues: Sequence[BoardIssue]) -> list[AsideEntry]:
    """The open ``stopped`` issues whose newest step set them aside."""
    asides = _newest_asides(records)
    found: list[AsideEntry] = []
    for issue in issues:
        record = asides.get(_number(issue.external_id))
        if record is None or STOPPED_LABEL not in issue.labels:
            continue
        payload = _payload(record)
        found.append(
            AsideEntry(
                number=_number(issue.external_id),
                title=issue.title,
                cause=str(payload.get("cause") or "unknown"),
                since=_moment(record.get("occurred_at")),
                waits_for=str(payload.get("waits_for") or ""),
            )
        )
    return found


def grouped(found: Sequence[AsideEntry]) -> list[tuple[str, list[AsideEntry]]]:
    """The entries by cause, the largest cause first, the oldest entry first."""
    causes: dict[str, list[AsideEntry]] = {}
    for entry in found:
        causes.setdefault(entry.cause, []).append(entry)
    oldest = datetime.max.replace(tzinfo=UTC)
    rows = [(cause, sorted(items, key=lambda e: e.since or oldest)) for cause, items in causes.items()]
    return sorted(rows, key=lambda row: (-len(row[1]), row[0]))


def report(found: Sequence[AsideEntry], now: datetime) -> dict[str, object]:
    """The report as JSON: the total, then each cause with its issues."""
    causes = [
        {"cause": cause, "count": len(items), "issues": [e.as_dict(now) for e in items]}
        for cause, items in grouped(found)
    ]
    return {"total": len(found), "causes": causes}


def lines(found: Sequence[AsideEntry], now: datetime) -> list[str]:
    """The report as text, one heading per cause and one line per issue."""
    if not found:
        return ["Nothing is set aside."]
    out = [f"{len(found)} issues set aside"]
    for cause, items in grouped(found):
        out += ["", f"{cause} ({len(items)})"]
        out += [
            f"  #{e.number}  {e.age_days(now):>5.1f} d  {e.title}  (back on {e.brings_back()})" for e in items
        ]
    return out


def _returned_since(records: Sequence[Mapping[str, object]], since: datetime) -> int:
    """How many set-aside issues came back by themselves since ``since``."""
    moments = (_moment(r.get("occurred_at")) for r in records if r.get("event_type") == CAME_BACK_EVENT)
    return sum(1 for moment in moments if moment is not None and moment >= since)


def _daily(records: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    return [_payload(r) for r in records if r.get("event_type") == RECORDED]


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def daily_count(
    records: Sequence[Mapping[str, object]], found: Sequence[AsideEntry], now: datetime
) -> dict[str, object]:
    """Today's count: per cause, what came back, the change and the days it has grown."""
    before = _daily(records)
    total = len(found)
    yesterday = before[-1] if before else None
    previous = _int(yesterday.get("total")) if yesterday else total
    streak = _int(yesterday.get("grown_days")) + 1 if yesterday and total > previous else 0
    return {
        "day": now.astimezone(UTC).date().isoformat(),
        "total": total,
        "causes": dict(Counter(entry.cause for entry in found).most_common()),
        "returned": _returned_since(records, now - timedelta(days=1)),
        "change": total - previous,
        "grown_days": streak,
    }


def lesson(count: Mapping[str, object]) -> dict[str, object]:
    """The lesson a count grown :data:`DAYS` days in a row raises, for its commonest cause."""
    causes = count.get("causes")
    top = next(iter(causes), "unknown") if isinstance(causes, dict) else "unknown"
    total = count.get("total")
    return {
        "cause": top,
        "title": f"Set-aside work grew {DAYS} days in a row, most of it for {top}",
        "body": (
            f"{total} issues are set aside, and the number grew on each of the last {DAYS} days. "
            f"The commonest cause is `{top}`: find why the machinery keeps giving up on it. "
            "`dev-org set-aside` lists them."
        ),
    }


class DailySetAside:
    """Once a day: one ``flow.set_aside`` count, and one lesson when it grew three days in a row."""

    def __init__(
        self,
        read: Callable[[], list[Record]],
        issues: Callable[[], Sequence[BoardIssue]],
        emit: Callable[[str, dict[str, object]], None],
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Bind the watch to the trace, the board's open issues, the event sink and the clock."""
        self._read = read
        self._issues = issues
        self._emit = emit
        self._now = now
        # The first count waits a while, so the loop's first passes read the board only for picking.
        self._due = now() + EVERY
        self._done: set[str] = set()

    def step(self) -> bool:
        """Write today's count when due and not yet written; say whether it was written."""
        now = self._now()
        if now < self._due:
            return False
        self._due = now + EVERY
        day = now.astimezone(UTC).date().isoformat()
        if day in self._done:
            return False
        records = self._read()
        self._done.add(day)
        if any(payload.get("day") == day for payload in _daily(records)):
            return False
        count = daily_count(records, entries(records, self._issues()), now)
        self._emit(RECORDED, count)
        if count["grown_days"] == DAYS:
            self._emit(GROWING, lesson(count))
        return True


__all__ = [
    "DAYS",
    "EVENTS",
    "GROWING",
    "RECORDED",
    "AsideEntry",
    "DailySetAside",
    "daily_count",
    "entries",
    "grouped",
    "lesson",
    "lines",
    "report",
]
