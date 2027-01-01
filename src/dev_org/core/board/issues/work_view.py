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

The view asks only for the task, attempt and event records it reads
(``WorkRecords``, issue #2935). Every store that keeps those satisfies it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from dev_org.core.observe.views.views.issue_state import is_known

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Attempt, Event, Task

#: A row whose newest data is older than this is "stale", not "in progress".
STALE_AFTER = timedelta(minutes=30)


class WorkRecords(Protocol):
    """The records the work overview reads; it saves nothing."""

    def get_task(self, task_id: str) -> Task | None:
        """Return the task with that ID, or None if it is not stored."""
        ...

    def all_tasks(self) -> list[Task]:
        """Return every task, in no guaranteed order."""
        ...

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        ...

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Return every event recorded for one attempt's run, in order."""
        ...


@dataclass
class _ActorTotals:
    """Mutable per-actor accumulators for the comparison view (issue #98)."""

    roles: set[str] = field(default_factory=set)
    volume: int = 0
    by_priority: dict[str, int] = field(default_factory=lambda: {"P0": 0, "P1": 0, "P2": 0})
    wait_seconds: list[float] = field(default_factory=list)
    files_per_issue: list[int] = field(default_factory=list)
    completed: int = 0
    failed_or_interrupted: int = 0

    def count_outcome(self, status: str) -> None:
        """Count a finished attempt as a success or a failure; running work is neither."""
        if status == "completed":
            self.completed += 1
        elif status in ("failed", "interrupted"):
            self.failed_or_interrupted += 1

    def count_task(self, task: Task, attempt: Attempt) -> None:
        """Count the task's priority, and how long it queued when both ends are known."""
        if task.priority in self.by_priority:
            self.by_priority[task.priority] += 1
        if task.created_at is not None and attempt.started_at is not None:
            self.wait_seconds.append(max((attempt.started_at - task.created_at).total_seconds(), 0))


@dataclass
class _Load:
    """Mutable workload counts for one role and agent pair (issue #97)."""

    statuses: dict[str, int] = field(
        default_factory=lambda: {"running": 0, "waiting": 0, "completed": 0, "failed": 0, "interrupted": 0}
    )
    handed_over: int = 0
    total: int = 0

    def count(self, status: str, *, handed_over: bool) -> None:
        """Count one attempt under its status, and as handed over when it was."""
        if status in self.statuses:
            self.statuses[status] += 1
        self.total += 1
        self.handed_over += int(handed_over)

    def row(self, role: str, agent: str) -> dict[str, object]:
        """The workload row for this pair, in the shape the readers expect."""
        return {
            "role": role,
            "agent_id": agent,
            "statuses": self.statuses,
            "handed_over": self.handed_over,
            "total": self.total,
        }


def _identity(attempt: Attempt) -> tuple[str, str]:
    """The attempt's role and agent, with the defaults shown for unknown identity."""
    return (attempt.role or "worker", attempt.agent_id or "worker-1")


class WorkView:
    """A read-only, deterministic view of active work from the event log.

    The engines own how they label their own progress: each agent adapter
    marks its ``task.progress`` events ``payload["agent_reported"] = True``
    (the ACP adapter, Claude Code, and Codex do). This view never keeps a
    list of engine names to decide what is agent-reported, so a new engine
    needs no change here — it only has to mark its own claims.
    """

    def __init__(self, *, store: WorkRecords, now: datetime | None = None) -> None:
        """Bind the view to the records it reads and a clock (injectable)."""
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
            # Each attempt reads only its own run's events (issue #193): a
            # task's retries/restarts produce one row per attempt, each with
            # its own attributable history, never the task's other attempts.
            # An event of a kind this reader does not know is left out, so
            # it is never read as activity (LOG-R33).
            events = sorted(
                (e for e in self.store.events_for_attempt(attempt.id) if is_known(e.event_type)),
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
        loads: dict[tuple[str, str], _Load] = {}
        for attempt in self._attempts():
            load = loads.setdefault(_identity(attempt), _Load())
            load.count(attempt.status, handed_over=self._was_handed_over(attempt))
        return [load.row(role, agent) for (role, agent), load in sorted(loads.items())]

    def _was_handed_over(self, attempt: Attempt) -> bool:
        """Whether a later attempt of the same task took this one's work over.

        A handover creates a new attempt of the task, so a sibling that started
        after this one means this one was handed over (issue #97).
        """
        started = attempt.started_at
        if started is None:
            return False
        siblings = self.store.attempts_for_task(attempt.task_id)
        return any(a.started_at is not None and a.started_at > started for a in siblings)

    def compare(self) -> list[dict[str, object]]:
        """Compare actors by workload measures, with the basis stated (issue #98).

        A31 requires comparing actors by issue volume, complexity, priority,
        and wait time, and stating the data basis and skew while separating
        activity from quality. Each actor (``agent_id``) gets one row whose
        measures come from the stored attempts and their tasks:

        - ``volume`` — how many attempts the actor ran (the workload basis).
        - ``by_priority`` — the P0/P1/P2 split of the tasks attempted.
        - ``wait_seconds`` — mean time from a task's creation to its attempt
          starting (queue time); the basis for "how long did work wait".
        - ``files_per_issue`` — the complexity proxy: mean files changed per
          attempt, from the engine's own progress claims. This is activity,
          not true complexity, and the row says so (A31's data basis).
        - ``activity`` vs ``quality`` — volume and mean wait are activity;
          ``completed`` and ``failed_or_interrupted`` are quality, shown
          separately so the view never ranks by raw activity alone (A31).

        A measure with no data for an actor is shown as unknown (``None``),
        never as zero, so hiding or missing basis does not imply absence of
        work.
        """
        actors: dict[str, _ActorTotals] = {}
        for attempt in self._attempts():
            self._accumulate_actor(actors, attempt)
        rows: list[dict[str, object]] = []
        for agent, actor in actors.items():
            waits = actor.wait_seconds
            files = actor.files_per_issue
            rows.append(
                {
                    "agent_id": agent,
                    "roles": sorted(actor.roles),
                    "volume": actor.volume,
                    "by_priority": actor.by_priority,
                    "wait_seconds": round(sum(waits) / len(waits)) if waits else None,
                    "files_per_issue": round(sum(files) / len(files), 1) if files else None,
                    "completed": actor.completed,
                    "failed_or_interrupted": actor.failed_or_interrupted,
                    # A31: the basis is the stored attempts and their tasks;
                    # complexity is proxied by the engine's own file claims.
                    "basis": "stored attempts + tasks; complexity is a files-changed proxy, activity "
                    "and quality are shown separately, missing data is unknown, never zero",
                }
            )
        rows.sort(key=lambda r: -int(str(r["volume"])))
        return rows

    def _accumulate_actor(self, actors: dict[str, _ActorTotals], attempt: Attempt) -> None:
        """Add one attempt's measures to its actor's totals (issue #98)."""
        role, agent = _identity(attempt)
        actor = actors.setdefault(agent, _ActorTotals())
        actor.roles.add(role)
        actor.volume += 1
        actor.count_outcome(attempt.status)
        task = self.store.get_task(attempt.task_id)
        if task is not None:
            actor.count_task(task, attempt)
        actor.files_per_issue.extend(_files_claimed(self.store.events_for_attempt(attempt.id)))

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
            "attempt_id": attempt.id,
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
        claims = _claims(events, "task.progress")
        if claims:
            last = claims[-1]
            return _claimed(_describe(_payload(last)), last)
        started = _claims(events, "session.started")
        if started:
            return _claimed("starting session", started[-1])
        return {"progress": None, "agent_reported": False, "recorded_at": None}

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
    return _payload(event).get("agent_reported") is True


def _payload(event: Event) -> dict[str, object]:
    """The event's payload, or an empty one when it is not a mapping."""
    return event.payload if isinstance(event.payload, dict) else {}


def _claims(events: list[Event], event_type: str) -> list[Event]:
    """The events of one type that the engine marked as its own claim, oldest first."""
    return [e for e in events if e.event_type == event_type and _agent_reported(e)]


def _claimed(progress: str, event: Event) -> dict[str, object]:
    """The row's progress fields for one claim the engine made, stamped with its time."""
    return {
        "progress": progress,
        "agent_reported": True,
        "recorded_at": (event.recorded_at or event.occurred_at).isoformat(),
    }


def _files_claimed(events: list[Event]) -> list[int]:
    """The files-changed counts the engine's progress events report, zero and junk left out."""
    counts = (_payload(e).get("files_changed") for e in events if e.event_type == "task.progress")
    return [c for c in counts if isinstance(c, int) and c > 0]


def _describe(payload: dict[str, object]) -> str:
    """A short human phrase for a progress payload.

    Prefers the most concrete evidence the engine recorded (a commit it made,
    then files touched), then any free text, then a file count; never passes
    a number off as a statement of work.
    """
    phrase = _work_done(payload) or _engine_words(payload)
    if phrase:
        return phrase
    count = payload.get("files_changed")
    return f"{count} file(s) changed" if isinstance(count, int) else ""


def _work_done(payload: dict[str, object]) -> str:
    """The concrete work the engine recorded: the commit it made, else the files it touched."""
    commit = _text(payload, "commit_subject")
    if commit:
        return f"committed: {commit[:140]}"
    files = payload.get("files")
    names = [str(f) for f in files[:3]] if isinstance(files, list) else []
    return f"touched {', '.join(names)}" if names else ""


def _engine_words(payload: dict[str, object]) -> str:
    """What the engine said about its work, else what it was asked, when nothing concrete is on file."""
    text = _text(payload, "text")
    if text:
        return text[:160]
    prompt = _text(payload, "prompt")
    return f"asked: {prompt[:120]}" if prompt else ""


def _text(payload: dict[str, object], key: str) -> str:
    """A payload field as trimmed text, empty when it is missing, blank or not text."""
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


__all__ = ["STALE_AFTER", "WorkRecords", "WorkView"]
