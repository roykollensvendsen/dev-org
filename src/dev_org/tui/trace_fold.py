"""What the live screens need from the trace, kept between refreshes (issue #5215).

Each refresh of ``dev-org top`` used to walk every record of the day once per
figure. :class:`TraceFold` keeps those figures and takes only the records added
since the last refresh, so a refresh costs time for the new lines alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.flow import hourly as flow_hourly
from dev_org.follow.trace_tail import ENDS, STARTS, issue_number, record_issue
from dev_org.tui.real_events import EventFold

if TYPE_CHECKING:
    from collections.abc import Iterable

Record = dict[str, object]


def _payload(record: Record) -> Record:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


class TraceFold:
    """The deliveries, skips, merges, nodes, idle spell and events of one growing record list."""

    def __init__(self) -> None:
        """Nothing read yet; ``walked`` counts every record taken in since."""
        self.walked = 0
        self.clear()

    def clear(self) -> None:
        """Forget every figure, before a list that is not the one read so far grown longer."""
        self.open: dict[int, Record] = {}
        self.last: dict[int, object] = {}
        self.skipped: dict[int, Record] = {}
        self.sent: dict[int, str] = {}
        self.outcomes: list[Record] = []
        self.idle: list[Record] = []
        self.events = EventFold()

    def add(self, records: Iterable[Record]) -> TraceFold:
        """Take in more records; returns itself for chaining."""
        for record in records:
            self.walked += 1
            self._note_delivery(record)
            self._note_skip(record)
            self._note_node(record)
            self._note_idle(record)
            if flow_hourly.outcome(record) is not None:
                self.outcomes.append(record)
            self.events.add(record)
        return self

    def _note_delivery(self, record: Record) -> None:
        """Change the open deliveries by one record, and note when each was last heard from."""
        number = record_issue(record)
        if number is None:
            return
        kind = record.get("event_type")
        if kind in STARTS:
            self.open[number] = {**_payload(record), "picked_at": record.get("occurred_at")}
        elif kind == "loop.engine_chosen" and number in self.open:
            self.open[number]["engine"] = _payload(record).get("engine")
        elif kind in ENDS:
            self.open.pop(number, None)
        if number in self.open and kind != "loop.skipped":
            self.last[number] = record.get("occurred_at")

    def _note_skip(self, record: Record) -> None:
        """Keep each issue's latest skip, in the order the loop last named them."""
        if record.get("event_type") != "loop.skipped":
            return
        number = issue_number(_payload(record).get("external_id"))
        if number is not None:
            self.skipped.pop(number, None)
            self.skipped[number] = _payload(record)

    def _note_node(self, record: Record) -> None:
        """Keep the node each issue was last sent to."""
        if record.get("event_type") != "node.started":
            return
        issue = str(_payload(record).get("issue") or "")
        if issue.isdigit():
            self.sent[int(issue)] = str(_payload(record).get("node") or "")

    def _note_idle(self, record: Record) -> None:
        """Keep the newest idle spell's record and the flow records after it, which may end it."""
        kind = str(record.get("event_type") or "")
        if kind == "flow.idle":
            self.idle = [record]
        elif self.idle and kind.startswith("flow."):
            self.idle.append(record)
