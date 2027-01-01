"""The follow screen's and the org screen's events, read from the loop's trace (issue #1239).

The demo's follow list holds rows of (time, mark, who, where, what). This
module turns the trace's own events into those rows: an issue picked, a file
changed, a commit, a pull request opened or merged, a delivery ended or
failed. Events the view has no row for are left out.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, tzinfo

from rich.text import Text

from dev_org.entries.tui.world import at, ref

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


def fold_skips(records: list[dict[str, object]]) -> list[dict[str, object]]:
    """The records with each issue's ``loop.skipped`` kept only when its reason changes (issue #1338).

    The loop writes a skip for every issue it passes over on every look, about
    forty a minute, which would push the work rows off the screen.
    """
    last: dict[object, object] = {}
    kept = []
    for record in records:
        if record.get("event_type") == "loop.skipped":
            key = issue_of(record)
            reason = _payload(record).get("reason")
            if key in last and last[key] == reason:
                continue
            last[key] = reason
        kept.append(record)
    return kept


def events(records: list[dict[str, object]], *, project: str, zone: tzinfo | None) -> list[Row]:
    """The newest shown events of the trace in time order, oldest first (issue #1331).

    The trace is written by several writers, so its lines are not always in
    time order; a stable sort keeps same-time events in the order written.
    """
    ordered = fold_skips(sorted(records, key=_when))
    # Only the newest KEEP rows are shown, so format from the newest back and
    # stop there: a day's trace holds over ten thousand events (issue #1339).
    newest: list[Row] = []
    for record in reversed(ordered):
        row = event_row(record, project=project, zone=zone)
        if row is not None:
            newest.append(row)
            if len(newest) == KEEP:
                break
    newest.reverse()
    return newest
