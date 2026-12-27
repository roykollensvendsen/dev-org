"""The follow screen's and the org screen's events, read from the loop's trace (issue #1239).

The demo's follow list holds rows of (time, mark, who, where, what). This
module turns the trace's own events into those rows: an issue picked, a file
changed, a commit, a pull request opened or merged, a delivery ended or
failed. Events the view has no row for are left out.
"""

from __future__ import annotations

import re
from bisect import bisect_left, insort
from datetime import UTC, datetime, tzinfo

from rich.text import Text

from dev_org.tui.world import at, ref

#: One row of the follow list: time, mark, who, where, what happened.
Row = tuple[str, str, Text, Text, str]

#: The newest events kept, as the demo keeps them.
KEEP = 400

#: Each trace event the view shows: its mark and the words for what happened.
SHOWN: dict[str, tuple[str, str]] = {
    "loop.picked": ("running", "picked"),
    "delivery.picked": ("running", "picked"),
    "delivery.started": ("running", "started"),
    "work.edited": ("running", "changed a file"),
    "work.committed": ("running", "committed"),
    "pr.opened": ("checking", "opened a PR"),
    "pr.merged": ("done", "merged"),
    "delivery.finished": ("done", "delivery finished"),
    "delivery.ended": ("done", "delivery ended"),
    "delivery.quiet": ("quiet", "went quiet"),
    "delivery.ci_red": ("failed", "checks failed"),
    "loop.failed": ("failed", "failed"),
    "attempt.died": ("failed", "attempt died"),
    "loop.skipped": ("waiting", "not picked"),
    "loop.lane_held": ("waiting", "lane held"),
}


def _payload(record: dict[str, object]) -> dict[str, object]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def issue_of(record: dict[str, object]) -> int | None:
    """The issue an event is about, from whichever field the writer filled."""
    payload = _payload(record)
    for raw in (
        payload.get("external_id"),
        record.get("external_id"),
        payload.get("issue"),
        record.get("task_id"),
    ):
        found = re.search(r"(\d+)$", str(raw or ""))
        if found:
            return int(found.group(1))
    return None


def _clock(record: dict[str, object], zone: tzinfo | None) -> str:
    try:
        when = datetime.fromisoformat(str(record.get("occurred_at") or ""))
    except ValueError:
        return "--:--"
    return when.astimezone(zone).strftime("%H:%M")


def _what(event_type: str, words: str, payload: dict[str, object]) -> str:
    pr = payload.get("pr")
    detail = {
        "loop.picked": payload.get("title"),
        "delivery.picked": payload.get("title"),
        "work.edited": payload.get("path") or payload.get("file"),
        "pr.opened": f"#{pr}" if pr else None,
        "pr.merged": f"PR #{pr}" if pr else None,
        "loop.skipped": payload.get("reason"),
        "loop.lane_held": payload.get("reason"),
        "loop.failed": str(payload.get("error") or "").splitlines()[0] if payload.get("error") else None,
    }.get(event_type)
    return f"{words}: {detail}" if detail else words


def event_row(record: dict[str, object], *, project: str, zone: tzinfo | None) -> Row | None:
    """One trace event as the demo's (time, mark, who, where, what), or None when not shown."""
    event_type = str(record.get("event_type") or "")
    if event_type not in SHOWN:
        return None
    state, words = SHOWN[event_type]
    payload = _payload(record)
    number = issue_of(record)
    who = ref(project, number) if number is not None else Text(project, style="grey70")
    lane = payload.get("lane")
    where = at("hub", None, str(lane) if lane else None)
    return (_clock(record, zone), state, who, where, _what(event_type, words, payload))


def _when(record: dict[str, object]) -> datetime:
    """When an event happened, for sorting; an unreadable time sorts first (issue #1331)."""
    try:
        when = datetime.fromisoformat(str(record.get("occurred_at") or ""))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


class EventFold:
    """The shown events in time order, taking one record at a time (issues #1331, #5215).

    The trace is written by several writers, so its lines are not always in time
    order; same-time events keep the order written. The loop writes a skip for
    every issue it passes over on every look, about forty a minute, so each
    issue's skip is kept only when its reason changes (issue #1338).
    """

    def __init__(self) -> None:
        """No event yet."""
        self._kept: list[Placed] = []
        self._skips: dict[int | None, list[Placed]] = {}
        self._count = 0
        self._drawn: tuple[int, str, tzinfo | None, list[Row]] | None = None

    def add(self, record: dict[str, object]) -> None:
        """Put one record in its place in time, when the view shows its kind."""
        if record.get("event_type") not in SHOWN:
            return
        self._count += 1
        placed = (_when(record), self._count, record)
        if record.get("event_type") == "loop.skipped":
            self._add_skip(placed)
        else:
            insort(self._kept, placed)

    def _add_skip(self, placed: Placed) -> None:
        """Keep a skip that changes its issue's reason, and judge the skip after it anew."""
        skips = self._skips.setdefault(issue_of(placed[2]), [])
        at = bisect_left(skips, placed)
        before = _reason(skips[at - 1]) if at else _NO_SKIP
        after = skips[at] if at < len(skips) else None
        reason = _reason(placed)
        if after is not None and (before == _reason(after)) != (reason == _reason(after)):
            self._turn(after)
        if reason != before:
            insort(self._kept, placed)
        skips.insert(at, placed)

    def _turn(self, placed: Placed) -> None:
        """Drop a kept skip, or keep a dropped one."""
        at = bisect_left(self._kept, placed)
        if at < len(self._kept) and self._kept[at][1] == placed[1]:
            del self._kept[at]
        else:
            self._kept.insert(at, placed)

    def rows(self, *, project: str, zone: tzinfo | None) -> list[Row]:
        """The newest :data:`KEEP` events as rows, oldest first, drawn anew after a new one (issue #1339)."""
        if self._drawn is None or self._drawn[:3] != (self._count, project, zone):
            found = (event_row(record, project=project, zone=zone) for _, _, record in self._kept[-KEEP:])
            rows = [row for row in found if row is not None]
            self._drawn = (self._count, project, zone, rows)
        return list(self._drawn[3])


#: An event's time, its place in the order written, and its record.
Placed = tuple[datetime, int, dict[str, object]]
#: Stands for the reason before an issue's first skip; equal to no reason a record holds.
_NO_SKIP = object()


def _reason(placed: Placed) -> object:
    return _payload(placed[2]).get("reason")


def events(records: list[dict[str, object]], *, project: str, zone: tzinfo | None) -> list[Row]:
    """The newest shown events of the trace in time order, oldest first (issue #1331)."""
    fold = EventFold()
    for record in records:
        fold.add(record)
    return fold.rows(project=project, zone=zone)
