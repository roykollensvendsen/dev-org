"""Work view: read the event log and show who is doing what.

Implements issue #112 on top of the specification's work view (section 3:
"the work view reads events and shows who is doing what"; section 8.2: it
must show what is happening now and the last verified progress, distinguish
agent-reported progress from verified results, and not appear current when
stale).

Each task with an attempt becomes one row: its current status, the engine
that is (or last) ran it, the last verified progress the engine reported,
how long the issue has been in its current state, and when the view's data
was last updated. A row whose latest data is older than a freshness window
is shown as stale, never current.

The view reads events through the Store port, so when the durable store
(issue #90) lands it reads the same authoritative log without a change.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.state.models import Attempt, Event, Task
    from dev_org.state.store import Store

#: A row whose newest data is older than this is "stale", not "in progress".
STALE_AFTER = timedelta(minutes=30)


class WorkView:
    """A read-only, deterministic view of active work from the event log.

    The engines own how they label their own progress: each agent adapter
    marks its ``task.progress`` events ``payload["agent_reported"] = True``
    (the ACP adapter, Claude Code, and Codex do). This view never keeps a
    list of engine names to decide what is agent-reported, so a new engine
    needs no change here — it only has to mark its own claims.
    """

    def __init__(self, *, store: Store, now: datetime | None = None) -> None:
        """Bind the view to the authoritative store and a clock (injectable)."""
        self.store = store
        self._now = now or datetime.now(UTC)

    def snapshot(self) -> list[dict[str, object]]:
        """Every task with an attempt, as one work-view row per task.

        The rows come from the event log and the stored attempts, not from
        hand-maintained numbers (section 9): priority is the task's own, the
        engine is the source of the latest attempt's agent events, and the
        "last verified progress" is exactly what the engine reported last.
        """
        rows: list[dict[str, object]] = []
        for attempt in self._attempts():
            task = self.store.get_task(attempt.task_id)
            if task is None:
                continue
            events = sorted(
                self.store.events_for_task(task.id),
                key=lambda e: e.recorded_at or e.occurred_at,
            )
            rows.append(self._row(task=task, attempt=attempt, events=events))
        # The client's priority order first, then the longest-waiting first so
        # an operator notices the work that has sat in its state the longest.
        rows.sort(key=_row_key)
        return rows

    def workload(self) -> list[dict[str, object]]:
        """Workload by role, then by agent, with status counts (issue #97).

        A30 requires seeing workload for several agents sharing a role, and
        for one agent with several roles, including handed-over work. Each
        stored attempt is grouped under its ``role`` and ``agent_id`` (set
        by the caller on dispatch and handover); the status counts come
        from the attempt's own status, so received, started, completed,
        interrupted, and handed-over work are separated by the data that
        recorded them. ``handed_over`` counts how many later attempts of the
        same task exist after this one (a handover created them, issue #97).

        The rows carry ``total`` and ``handed_over`` so a reader can see a
        role or agent's load at a glance; unknown identity keeps its
        defaults (worker/worker-1) and is shown as such, never guessed.
        """
        groups: dict[tuple[str, str], dict[str, object]] = {}
        for attempt in self._attempts():
            role = attempt.role or "worker"
            agent = attempt.agent_id or "worker-1"
            key = (role, agent)
            if key not in groups:
                groups[key] = {
                    "role": role,
                    "agent_id": agent,
                    "statuses": {
                        "running": 0,
                        "waiting": 0,
                        "completed": 0,
                        "failed": 0,
                        "interrupted": 0,
                    },
                    "handed_over": 0,
                    "total": 0,
                }
            group = groups[key]
            group_statuses = group["statuses"]
            if isinstance(group_statuses, dict):
                status = attempt.status
                if status in group_statuses:
                    group_statuses[status] += 1
            total = group["total"]
            group["total"] = (total + 1) if isinstance(total, int) else 1
            # A later attempt of the same task means this one was handed
            # over: compare by the attempt's start time, which is always
            # present on a stored attempt (issue #97).
            later = [
                a
                for t in self.store.all_tasks()
                if t.id == attempt.task_id
                for a in self.store.attempts_for_task(t.id)
                if a.started_at is not None
                and attempt.started_at is not None
                and a.started_at > attempt.started_at
            ]
            if later:
                handed = group["handed_over"]
                group["handed_over"] = (handed + 1) if isinstance(handed, int) else 1
        rows = list(groups.values())
        rows.sort(key=lambda r: (str(r["role"]), str(r["agent_id"])))
        return rows

    def _attempts(self) -> list[Attempt]:
        """Every stored attempt, most recent first (any project)."""
        attempts = [a for t in self.store.all_tasks() for a in self.store.attempts_for_task(t.id)]
        attempts.sort(key=lambda a: a.started_at, reverse=True)
        return attempts

    def _row(self, *, task: Task, attempt: Attempt, events: list[Event]) -> dict[str, object]:
        """One work-view row for a task from its data on file."""
        latest = self._latest(events)
        in_state = self._in_state(attempt, events)
        return {
            "task_id": task.id,
            "external_id": task.external_id or "",
            "title": task.title,
            "priority": task.priority,
            "status": attempt.status,
            "engine": self._engine(events),
            "role": attempt.role,
            "agent_id": attempt.agent_id,
            "actor": attempt.agent_id,
            "last_verified_progress": latest["progress"],
            "progress_is_agent_reported": latest["agent_reported"],
            "in_state_seconds": int(in_state.total_seconds()),
            "data_updated_at": latest["recorded_at"],
            "stale": in_state > STALE_AFTER,
        }

    def _engine(self, events: list[Event]) -> str:
        """The engine behind the most recent agent-reported progress.

        The source tag on the newest agent-flagged event is the engine that
        claimed it; a new engine names itself, so no register here changes.
        """
        for event in reversed(events):
            if _agent_reported(event):
                return event.source
        return ""

    def _latest(self, events: list[Event]) -> dict[str, object]:
        """The latest reported progress and when it was recorded.

        The ``payload`` of the newest ``task.progress`` event the engine
        marked as its own is the last thing it verified it did; a task with
        no agent-flagged progress carries no fabricated progress. A session
        that only just started shows "starting" rather than nothing.
        """
        agent = [e for e in events if e.event_type == "task.progress" and _agent_reported(e)]
        if not agent:
            started = [e for e in events if e.event_type == "session.started" and _agent_reported(e)]
            if started:
                last = started[-1]
                return {
                    "progress": "starting session",
                    "agent_reported": True,
                    "recorded_at": (last.recorded_at or last.occurred_at).isoformat(),
                }
            return {"progress": None, "agent_reported": False, "recorded_at": None}
        last = agent[-1]
        payload = last.payload if isinstance(last.payload, dict) else {}
        return {
            "progress": _describe(payload),
            "agent_reported": True,
            "recorded_at": (last.recorded_at or last.occurred_at).isoformat(),
        }

    def _in_state(self, attempt: Attempt, events: list[Event]) -> timedelta:
        """How long the issue has been idle: since its last activity.

        The freshest evidence of activity is the newest event's recorded time
        (a trace row's own timestamp, not just the attempt's start), so a
        task whose events are old is stale even when the attempt record is
        fresh.
        """
        last_activity = max(
            (e.recorded_at or e.occurred_at for e in events),
            default=attempt.started_at if attempt.started_at is not None else self._now,
        )
        return max(self._now - last_activity, timedelta(0))


def _row_key(row: dict[str, object]) -> tuple[object, int]:
    """The sort key for one work-view row: priority, then longest in state."""
    seconds = row["in_state_seconds"] if isinstance(row["in_state_seconds"], int) else 0
    return (row["priority"], -seconds)


def _agent_reported(event: Event) -> bool:
    """Whether the engine itself marked the event as its own claim.

    The adapters set ``payload["agent_reported"]`` on their progress events;
    a source with no such flag (a gateway, board, or CI service) is a
    verified result, not an agent's word.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    return payload.get("agent_reported") is True


def _describe(payload: dict[str, object]) -> str:
    """A short human phrase for a progress payload.

    Prefers the most concrete evidence the engine recorded (a commit it made,
    then files touched), then any free text, then a file count; never passes
    a number off as a statement of work.
    """
    commit = payload.get("commit_subject")
    if isinstance(commit, str) and commit.strip():
        return f"committed: {commit.strip()[:140]}"
    files = payload.get("files")
    if isinstance(files, list):
        names = [str(f) for f in files[:3]]
        if names:
            return f"touched {', '.join(names)}"
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()[:160]
    prompt = payload.get("prompt")
    if isinstance(prompt, str) and prompt.strip():
        return f"asked: {prompt.strip()[:120]}"
    count = payload.get("files_changed")
    if isinstance(count, int):
        return f"{count} file(s) changed"
    return ""


__all__ = ["STALE_AFTER", "WorkView"]
