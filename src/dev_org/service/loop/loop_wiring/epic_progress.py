"""Keep each open epic's progress list true, one look at a time (issue #5671).

An epic is an issue that collects others, its children. The rules and the
texts are in ``dev_org.core.plan.spec.epic``; this step hands them GitHub's issues at
each merge pass. The first look reads every issue once. Each later look asks
only for what has changed since, so a quiet look costs one call and writes
nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.core.plan.spec.epic import EpicBoard, child_issue, children_from, decide_epic_update, last_change
from dev_org.model.names.labels import TYPE_EPIC_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    Row = dict[str, object]
    Sink = Callable[[str, dict[str, object]], None]

#: What a GitHub read or write raises: an HTTP error (RuntimeError), a wrong
#: answer shape (TypeError, ValueError, KeyError), or a network failure (OSError).
_FAILURES = (RuntimeError, TypeError, ValueError, KeyError, OSError)

#: How far back each read overlaps the last one, for an issue changed while it ran.
_OVERLAP = timedelta(minutes=5)


class EpicSource(EpicBoard, Protocol):
    """The board the epics live on: the GitHub adapter, or a stand-in."""

    def issues_changed_since(self, since: str) -> list[dict[str, object]]:
        """Each issue changed at or after ``since``; every issue when it is empty."""
        ...


def _local_now() -> datetime:
    """The moment it is in the hub's own time zone, as the block shows it."""
    return datetime.now(UTC).astimezone()


def _is_epic(row: Mapping[str, object]) -> bool:
    labels = row.get("labels")
    return isinstance(labels, list) and TYPE_EPIC_LABEL in labels


def _core_row(row: Mapping[str, object]) -> Row:
    """One issue as the epic rules read it; an open one has no reason for closing."""
    closed = row.get("state") == "closed"
    return {
        "external_id": str(row["number"]),
        "title": row.get("title"),
        "body": row.get("body"),
        "state": row.get("state"),
        "closed_as": row.get("state_reason") if closed else None,
    }


class EpicProgress:
    """The epics and their children as last read, kept for as long as the loop runs."""

    def __init__(self, now: Callable[[], datetime] = _local_now) -> None:
        """Start with nothing read; ``now`` gives the time a block is stamped with."""
        self._now = now
        self._epics: dict[str, Row] = {}
        self._children: dict[str, Row] = {}
        self._open: dict[str, str] = {}
        self._since = ""

    def look(self, board: EpicSource, on_event: Sink) -> dict[str, str] | None:
        """Update each open epic whose children changed; a failure is recorded, never raised.

        Answers the open issues this look read, so the rest of the merge pass
        needs no read of its own (issue #5683): each number, with when it was
        first seen reopened, or empty. None when they could not be read.
        """
        try:
            self._read(board)
        except _FAILURES as error:
            on_event("epic.progress_failed", {"error": str(error)})
            return None
        for number, epic in self._epics.items():
            if epic["state"] == "open":
                self._update(board, on_event, int(number), str(epic["body"] or ""))
        return dict(self._open)

    def _read(self, board: EpicSource) -> None:
        """Take in the issues changed since the last read that succeeded."""
        rows = board.issues_changed_since(self._since)
        for row in rows:
            self._keep(row)
        if rows:
            newest = max(datetime.fromisoformat(str(row["updated_at"])) for row in rows)
            self._since = (newest - _OVERLAP).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _keep(self, row: Mapping[str, object]) -> None:
        """Keep the issue as an epic or as a child, and forget what it was before."""
        kept = _core_row(row)
        number = str(kept["external_id"])
        self._epics.pop(number, None)
        self._children.pop(number, None)
        if _is_epic(row):
            self._epics[number] = kept
        elif child_issue(kept) is not None:
            self._children[number] = kept
        self._note_open(number, row)

    def _note_open(self, number: str, row: Mapping[str, object]) -> None:
        """Keep an open issue's number and when it was reopened; forget a closed one.

        GitHub's list says that an issue was reopened, not when. The change that
        first showed it is the closest time known, and later changes keep it.
        """
        reopened = str(row["updated_at"]) if row.get("state_reason") == "reopened" else ""
        known = self._open.pop(number, "")
        if row.get("state") == "open":
            self._open[number] = known or reopened

    def _update(self, board: EpicSource, on_event: Sink, epic: int, body: str) -> None:
        """Write one epic's block when its kept text no longer matches its children."""
        rows = list(self._children.values())
        if not last_change(body, children_from(rows, epic=epic)):
            return
        try:
            report = decide_epic_update(board, epic=epic, rows=rows, when=self._now())
        except _FAILURES as error:
            on_event("epic.progress_failed", {"epic": epic, "error": str(error)})
            return
        if report:
            on_event("epic.progress_written", {"epic": epic, "report": report})


__all__ = ["EpicProgress", "EpicSource"]
