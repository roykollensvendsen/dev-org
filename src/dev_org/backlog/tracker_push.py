"""Record a task change in the store first, then push it to a tracker (epic #4283).

Step 4 of the own-backlog plan (`docs/design/own-backlog.md`): the durable
store owns a task's status, labels and dependencies, and a tracker shows a
copy. So a change is recorded in the store before any call reaches the
tracker, and the stored copy is the one pushed. A push that fails is retried
on the next look until the tracker shows the stored state; every attempt is
written to the trace.

This module never names a tracker (ADR-DEV-012): it works against a
:class:`TrackerPusher`, and the caller (the loop wiring) supplies the concrete
adapter. The store's whole ``BacklogStore`` contract lives in state; this
module asks for only the two methods it needs, so a caller can hand in a store
even when it keeps the rest of the contract.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime

    from dev_org.state.models import BacklogChange, BacklogTask
    from dev_org.state.store import BacklogStore


#: The fields dev-org owns and pushes to a tracker's copy, in the store's vocabulary.
TRACKED_FIELDS = ("status", "labels", "dependencies")

#: The trace event each kind of push attempt carries.
SENT_EVENT = "tracker_push.sent"


@runtime_checkable
class TrackerPusher(Protocol):
    """How a tracker's copy of a task is read and written by a sender.

    ``snapshot`` answers what the tracker currently shows for a task in the
    store's vocabulary (the keys of :data:`TRACKED_FIELDS`), or None when the
    tracker has no copy of it yet. ``push`` writes the stored task's owned
    fields to the tracker's copy and raises when the tracker refuses. Both
    take the stored task, so the adapter can find the task's number in the
    tracker from ``task.tracker_numbers``.
    """

    def snapshot(self, task: BacklogTask) -> Mapping[str, object] | None:
        """What the tracker currently shows for the task, or None when it has no copy."""
        ...

    def push(self, task: BacklogTask) -> None:
        """Write the stored task's status, labels and dependencies to the tracker; raises on failure."""
        ...


def differs(task: BacklogTask, snapshot: Mapping[str, object] | None) -> bool:
    """Whether the tracker's copy differs from the stored task on the owned fields.

    A task with no tracker copy (None) always differs, so the sender creates
    the copy rather than skip the task.
    """
    if snapshot is None:
        return True
    return any(getattr(task, field) != snapshot.get(field) for field in TRACKED_FIELDS)


def record_and_push(  # noqa: PLR0913 - the store, pusher and task that name the change, plus who, when and the sink
    store: BacklogStore,
    pusher: TrackerPusher,
    task: BacklogTask,
    *,
    by: str,
    at: datetime,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> BacklogChange | None:
    """Record a change to the task in the store, then push it to the tracker.

    The change is kept in the store first, so it survives a push that fails
    (AC1). Only a change that differs from the stored task returns a
    :class:`BacklogChange`; a same save records none and pushes nothing. Each
    attempt is written to the trace: ``tracker_push.sent`` on a success,
    ``tracker_push.failed`` on a refusal. The attempt is best-effort: a failed
    push never loses the stored change, which the next look pushes again.
    """
    change = store.save_backlog_task(task, by=by, at=at)
    if change is not None:
        _push_one(pusher, task, on_event)
    return change


def push_pending(
    store: BacklogStore,
    pusher: TrackerPusher,
    *,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> list[str]:
    """Push every stored task whose tracker copy differs, once (AC2, AC3).

    The sender a loop runs each look: for each stored task it compares the
    tracker's copy with the store and re-pushes the ones that differ, so a
    push that failed on an earlier look is retried until the tracker shows the
    stored state. Each attempt is recorded in the trace; a task whose copy is
    up to date is left untouched. Returns the ids pushed this look.
    """
    pushed: list[str] = []
    for task in store.all_backlog_tasks():
        try:
            snapshot = pusher.snapshot(task)
        except Exception as error:  # noqa: BLE001 - an unreadable tracker never stops the look
            _record(on_event, "tracker_push.read_failed", {"task_id": task.id, "error": str(error)})
            continue
        if not differs(task, snapshot):
            continue
        if _push_one(pusher, task, on_event):
            pushed.append(str(task.id))
    return pushed


def _push_one(
    pusher: TrackerPusher, task: BacklogTask, on_event: Callable[[str, dict[str, object]], None] | None
) -> bool:
    """Push one stored task, record the attempt, and say whether it landed."""
    try:
        pusher.push(task)
    except Exception as error:  # noqa: BLE001 - a refused push is a fact, never a crash
        _record(on_event, "tracker_push.failed", {"task_id": task.id, "error": str(error)})
        return False
    _record(on_event, SENT_EVENT, {"task_id": task.id})
    return True


def _record(
    on_event: Callable[[str, dict[str, object]], None] | None, event_type: str, payload: dict[str, object]
) -> None:
    """Write one trace event, when a sink is given."""
    if on_event is not None:
        on_event(event_type, payload)


__all__ = [
    "SENT_EVENT",
    "TRACKED_FIELDS",
    "TrackerPusher",
    "differs",
    "push_pending",
    "record_and_push",
]
