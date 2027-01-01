"""Let the loop's look pick from the stored tasks when GitHub cannot be read (issue #4301).

The board read in :mod:`dev_org.service.hosts.board_wiring` falls back only to the kept copy
of the last good read. The work command's look reads through
:func:`fetch_open_issues` here instead, which then asks the hub's stored
backlog graph (epic #4283) and leaves the decision to
:mod:`dev_org.core.board.store.backlog_fallback`. It sits apart from ``board_wiring`` so the
many readers of that module do not lean on the store and the backlog rules.
``dev-org next`` reads through :func:`read_open_issues`, the same choice, so it
names what the loop would pick and when the stored copy was made (issue #5734).
``dev-org graph`` draws the stored tasks through :func:`stored_graph` when the
board is down, so the graph's door in the core never imports the stored
board (issue #6438).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues.backlog_graph.graph import BacklogCircleError, BacklogGraph
from dev_org.core.board.store.backlog_fallback import Emit, stored_board
from dev_org.core.board.store.stored_board import STORED_NOTICE, open_issues, stored_edges
from dev_org.core.board.store.task_diff_days import last_agreed_from_trace
from dev_org.foundation.state import forms, trace_file
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.hosts import board_wiring, hub_store

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.foundation.state.models import BacklogTask
    from dev_org.model.board.board import BoardIssue

__all__ = [
    "STORED_NOTICE",
    "BoardRead",
    "fetch_open_issues",
    "read_open_issues",
    "stored_graph",
    "stored_tasks_fallback",
]

#: What an unreachable or unreadable store raises while the fallback reads it.
_UNREADABLE_STORE: tuple[type[Exception], ...] = (*hub_store.UNREACHABLE, BacklogCircleError)


@dataclass(frozen=True)
class BoardRead:
    """The open issues a look picks from, and when the stored copy they came from was made.

    ``stored_at`` is None when GitHub (or the board read's own kept copy) answered.
    """

    issues: list[BoardIssue] = field(default_factory=list)
    stored_at: datetime | None = None


def _stored_copy() -> tuple[BacklogGraph, datetime | None]:
    """The stored tasks as one graph, and the moment the copy was last known right.

    The copy was right at its newest stored change, and at the newest look
    that compared it with GitHub and found no difference (issue #5251), as a
    quiet board writes no change. With no change kept yet the moment is None.
    """
    store = hub_store.open_hub_store(read_only=True)
    if store is None:
        message = "the store cannot be reached"
        raise OSError(message)
    changes = store.backlog_changes()
    if not changes:
        return BacklogGraph.of([]), None
    newest = max(change.changed_at for change in changes)
    agreed = last_agreed_from_trace()
    if agreed is not None:
        newest = max(newest, agreed)
    return BacklogGraph.read(store), newest


def _age(made: datetime | None) -> float:
    """The seconds since ``made``; infinite with no moment, so the copy is refused as stale."""
    return float("inf") if made is None else (datetime.now(UTC) - made).total_seconds()


def _journal(kind: str, payload: dict[str, object]) -> None:
    """Write one fallback record to the follow trace, shaped like the loop's own events."""
    record: dict[str, object] = {
        "event_type": kind,
        "task_id": "",
        "title": "",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": payload,
    }
    trace_file.append_record(forms.config_dir() / "follow.jsonl", record)


def stored_tasks_fallback(error: str, emit: Emit = _journal) -> BoardRead:
    """The stored open tasks the look picks from when GitHub cannot be read.

    Empty issues when the copy cannot be trusted. ``emit`` gets the fallback
    record; the loop journals it, a read-only view may pass one that keeps quiet.
    """
    made: list[datetime | None] = []

    def read() -> tuple[BacklogGraph, float]:
        graph, moment = _stored_copy()
        made.append(moment)
        return graph, _age(moment)

    issues = stored_board(read, error, emit, _UNREADABLE_STORE)
    return BoardRead(issues, made[0] if issues else None)


def read_open_issues(repo: str, emit: Emit = _journal) -> BoardRead:
    """The open issues from GitHub, or from a trusted stored copy when GitHub cannot be read.

    The board read's own kept copy is tried first, as it knows which issues an
    open pull request holds; the stored tasks come only when it has nothing.
    When GitHub answers the store is never read. With no trusted copy the
    board read's error is raised again.
    """
    try:
        return BoardRead(board_wiring.fetch_open_issues(repo))
    except DeliveryError as error:
        stored = stored_tasks_fallback(str(error), emit)
        if not stored.issues:
            raise
        return stored


def stored_graph(tasks: Sequence[BacklogTask]) -> tuple[list[BoardIssue], dict[int, list[int]]]:
    """The open issues among the stored ``tasks``, and the links between them, for the graph."""
    return open_issues(tasks), stored_edges(tasks)


def fetch_open_issues(repo: str) -> list[BoardIssue]:
    """The open issues the loop's look picks from; see :func:`read_open_issues`."""
    return read_open_issues(repo).issues
