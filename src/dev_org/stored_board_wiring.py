"""Let the loop's look pick from the stored tasks when GitHub cannot be read (issue #4301).

The board read in :mod:`dev_org.board_wiring` falls back only to the kept copy
of the last good read. The work command's look reads through
:func:`fetch_open_issues` here instead, which then asks the hub's stored
backlog graph (epic #4283) and leaves the decision to
:mod:`dev_org.core.backlog_fallback`. It sits apart from ``board_wiring`` so the
many readers of that module do not lean on the store and the backlog rules.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import board_wiring, hub_store
from dev_org.core.backlog_fallback import stored_board
from dev_org.core.backlog_graph.graph import BacklogCircleError, BacklogGraph
from dev_org.core.delivery_error import DeliveryError
from dev_org.core.task_diff_days import last_agreed_from_trace
from dev_org.state import forms, trace_file

if TYPE_CHECKING:
    from dev_org.core.board import BoardIssue

__all__ = ["fetch_open_issues", "stored_tasks_fallback"]

#: What an unreachable or unreadable store raises while the fallback reads it.
_UNREADABLE_STORE: tuple[type[Exception], ...] = (*hub_store.UNREACHABLE, BacklogCircleError)


def _stored_graph() -> tuple[BacklogGraph, float]:
    """The stored tasks as one graph, and the seconds since the copy was last known right.

    The copy was right at its newest stored change, and at the newest look
    that compared it with GitHub and found no difference (issue #5251), as a
    quiet board writes no change. With no change kept yet the age is
    infinite, so the copy is refused as stale.
    """
    store = hub_store.open_hub_store(read_only=True)
    if store is None:
        message = "the store cannot be reached"
        raise OSError(message)
    changes = store.backlog_changes()
    if not changes:
        return BacklogGraph.of([]), float("inf")
    newest = max(change.changed_at for change in changes)
    agreed = last_agreed_from_trace()
    if agreed is not None:
        newest = max(newest, agreed)
    return BacklogGraph.read(store), (datetime.now(UTC) - newest).total_seconds()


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


def stored_tasks_fallback(error: str) -> list[BoardIssue]:
    """The stored open tasks the look picks from when GitHub cannot be read."""
    return stored_board(_stored_graph, error, _journal, _UNREADABLE_STORE)


def fetch_open_issues(repo: str) -> list[BoardIssue]:
    """The open issues from GitHub, or from the stored tasks when GitHub cannot be read.

    The board read's own kept copy is tried first, as it knows which issues an
    open pull request holds; the stored tasks come only when it has nothing.
    When GitHub answers the store is never read.
    """
    try:
        return board_wiring.fetch_open_issues(repo)
    except DeliveryError as error:
        stored = stored_tasks_fallback(str(error))
        if not stored:
            raise
        return stored
