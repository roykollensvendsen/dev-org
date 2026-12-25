"""The owner's inbox: an issue from outside waits here until the owner lets it in (issue #4376).

An issue opened by somebody who maintains no module of the project is not
the owner's work yet. It waits in the inbox, and the loop's selection skips
it, until the owner accepts it. One the owner turns down stays out for good.
Each change of state is one ``issue.inbox`` record in the journal, and the
inbox can be read back from those records.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.log import make_record

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.core.board import BoardIssue
    from dev_org.core.log import LogRecord

#: The reason the loop gives for an issue that waits in the inbox.
INBOX_REASON = "waits for the owner in the inbox"

#: The journal's record of one change of inbox state.
INBOX_EVENT = "issue.inbox"

WAITING = "waiting"
ACCEPTED = "accepted"
DECLINED = "declined"

_WORDS = {
    WAITING: INBOX_REASON,
    ACCEPTED: "accepted by {by}",
    DECLINED: "turned down by {by}",
}


@dataclass
class Inbox:
    """Who maintains the project, and the owner's decision on each outside issue.

    ``decisions`` maps an issue's board id to ``accepted`` or ``declined``.
    An issue whose author is unknown is treated as the owner's own, so a
    board that does not name authors keeps working as before.
    """

    maintainers: frozenset[str]
    decisions: dict[str, str] = field(default_factory=dict)

    def is_outside(self, issue: BoardIssue) -> bool:
        """Whether somebody who maintains no module opened the issue."""
        return issue.author is not None and issue.author not in self.maintainers

    def waits(self, issue: BoardIssue) -> bool:
        """Whether the issue is kept from the loop: from outside and not accepted."""
        return self.is_outside(issue) and self.decisions.get(issue.external_id) != ACCEPTED

    def decide(
        self, issue: BoardIssue, state: str, *, by: str, project: str, at: datetime | None = None
    ) -> LogRecord:
        """Set the issue's inbox state and return the journal's one record of it."""
        if state not in _WORDS:
            message = f"unknown inbox state {state!r}"
            raise ValueError(message)
        if state == WAITING:
            self.decisions.pop(issue.external_id, None)
        else:
            self.decisions[issue.external_id] = state
        when = at or datetime.now(UTC)
        return make_record(
            INBOX_EVENT,
            project,
            {"state": state, "by": by, "decided_at": _utc_text(when)},
            issue=_number(issue.external_id),
            occurred_at=when,
            source="operator" if state != WAITING else "dev-org",
            text=_WORDS[state].format(by=by),
        )

    def replay(self, records: Iterable[LogRecord]) -> None:
        """Take each inbox decision from journal records, the last one for an issue winning."""
        for record in records:
            if record.event_type != INBOX_EVENT or record.issue is None:
                continue
            state = record.payload.get("state")
            key = str(record.issue)
            if state in (ACCEPTED, DECLINED):
                self.decisions[key] = str(state)
            else:
                self.decisions.pop(key, None)


def _utc_text(when: datetime) -> str:
    """A time as the journal writes it: UTC, to the second, ending in ``Z``."""
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(external_id: str) -> int | None:
    """The issue's number, or None when the board's id is not a number."""
    return int(external_id) if external_id.isdigit() else None


__all__ = ["ACCEPTED", "DECLINED", "INBOX_EVENT", "INBOX_REASON", "WAITING", "Inbox"]
