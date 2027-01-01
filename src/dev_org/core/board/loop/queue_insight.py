"""Queue delay insight: explain why a task has not advanced, read-only.

Implements the insight side of acceptance test A74: a human-identified MCP
client asks for the reason for a queue delay, and the answer goes straight
to the store through a core use case, with no dashboard in the path. This
module is the read-only use case; the MCP server that exposes it lives in
``dev_org.entries.api.mcp`` (ADR-DEV-013).

The delay reason is computed deterministically from the durable store: how
long the task has sat in its status, whether it is waiting on a CI check, and
which measurements are missing (no attempt, no verified progress, or progress
so old the row is stale). Source references and a time range are included so
the caller can see the basis, and a task the store does not know is reported
as unknown rather than fabricated.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.board.issues.work_view import STALE_AFTER, WorkRecords, WorkView

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import CiWaitCondition, Event

#: A clock the caller hands in: called with nothing, it returns the current time.
type Now = Callable[[], datetime]


class DelayRecords(WorkRecords, Protocol):
    """The records the delay explanation reads: the work overview's, and what a task waits on."""

    def events_for_task(self, task_id: str) -> list[Event]:
        """Return every event recorded for a task, in order."""
        ...

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        """Return the stored wait condition for a task, or None."""
        ...


def _wall_clock() -> datetime:
    """The real time, the default when the caller gives no clock."""
    return datetime.now(UTC)


def _pending_wait(wait: CiWaitCondition | None) -> dict[str, str] | None:
    """The CI check the task still waits on, or None when there is none or it has answered."""
    if wait is None or wait.resolved:
        return None
    return {"check_name": wait.check_name, "sha": wait.sha}


def _reasons(row: dict[str, Any], wait: dict[str, str] | None) -> list[str]:
    """Why the task has not advanced, in words: its status, its progress, then its CI wait."""
    reasons = [f"status is {row['status']}"]
    if row["status"] == "running":
        reasons.append(_running_reason(row))
    if wait is not None:
        reasons.append(f"waiting on CI check {wait['check_name']} for sha {wait['sha']}")
    return reasons


def _running_reason(row: dict[str, Any]) -> str:
    """What a running task is doing, as far as its last verified progress shows."""
    if row["stale"]:
        return "doing work, but its last verified progress is stale"
    return f"working on it; last verified progress {row['last_verified_progress'] or 'not yet reported'}"


def _missing_measurements(row: dict[str, Any]) -> list[str]:
    """The measurements the answer lacks: a recent report, or any report at all."""
    missing: list[str] = []
    if row["status"] == "running" and row["stale"]:
        missing.append("recent verified progress")
    if row["last_verified_progress"] is None and row["status"] != "waiting":
        missing.append("verified progress")
    return missing


class QueueInsight:
    """One read of the store: explain the delay for a task, without a dashboard."""

    def __init__(
        self,
        *,
        store: DelayRecords,
        now: datetime | None = None,
        clock: Now | None = None,
    ) -> None:
        """Bind the insight to the records it reads and a clock (injectable).

        ``now`` pins one instant; ``clock`` is read afresh on every call, so a
        long-lived service never answers from the time it was built. With
        neither, the wall clock is read at each call (issue #2234).
        """
        self.store = store
        self._clock: Now = clock or _wall_clock
        if now is not None:
            pinned = now
            self._clock = lambda: pinned

    @property
    def _view(self) -> WorkView:
        """The shared work view, read at the clock's current time."""
        return WorkView(store=self.store, now=self._clock())

    def delay_reason(self, task_id: str) -> dict[str, Any]:
        """The reason this task has not advanced, with its evidence.

        Returns status, how long the task has been in its state, the CI wait
        condition when one is pending, source/event references, the time range
        the reason covers, and which measurements are missing. A task the
        store does not know returns ``found: False``; it is never reported as
        a fabricated delay.
        """
        task = self.store.get_task(task_id)
        if task is None:
            return {
                "task_id": task_id,
                "found": False,
                "reason": "task is not known to the organization",
                "sources": [],
                "time_range": None,
                "missing_measurements": ["task"],
            }

        row = self._row(task_id)
        sources = [f"{e.event_type}:{e.id}" for e in self.store.events_for_task(task_id)]
        wait = _pending_wait(self.store.get_wait_condition(task_id))

        return {
            "task_id": task_id,
            "title": row["title"],
            "found": True,
            "status": row["status"],
            "priority": row["priority"],
            "reason": "; ".join(_reasons(row, wait)),
            "in_state_seconds": row["in_state_seconds"],
            "stale": row["stale"],
            "stale_after_seconds": int(STALE_AFTER.total_seconds()),
            "wait": wait,
            "sources": sources,
            "time_range": {
                "covered_from": task.created_at.isoformat(),
                "updated_at": row["data_updated_at"],
            },
            "missing_measurements": _missing_measurements(row),
            "last_verified_progress": row["last_verified_progress"],
            "progress_is_agent_reported": row["progress_is_agent_reported"],
        }

    def _row(self, task_id: str) -> dict[str, Any]:
        """The work-view row for one task, matching what ``dev-org follow`` shows.

        The insight reuses the same view the follow command reads, so a delay
        reason and the follow output cannot disagree about the facts; the
        source is the shared WorkView over the same records.
        """
        for row in self._view.snapshot():
            if row["task_id"] == task_id:
                return row
        return {
            "task_id": task_id,
            "title": "",
            "status": "Ready",
            "priority": "P2",
            "in_state_seconds": 0,
            "stale": False,
            "last_verified_progress": None,
            "progress_is_agent_reported": False,
            "data_updated_at": None,
        }


__all__ = ["DelayRecords", "Now", "QueueInsight"]
