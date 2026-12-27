"""Durable store: the persistence port and a deterministic in-memory adapter.

The persistence port (specification 10.1) covers transactional writes,
idempotency, reservations, the queue, inbox/outbox, and consistent reads.
This module defines the operations the core needs and provides a
deterministic in-memory implementation for development and contract tests;
a PostgreSQL adapter implements the same port later.

The in-memory store is a test double, not evidence of multi-worker
capacity (acceptance test A73 says so explicitly). It is durable only for
the lifetime of the process, which is exactly what the simulated-worker
tests in issue #5 need: a "restart" is a fresh store-backed service, and a
fresh service must recover the preserved state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.state import backlog_history

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from dev_org.state.models import (
        Attempt,
        BacklogChange,
        BacklogTask,
        CiWaitCondition,
        ClientSession,
        Event,
        KnowledgeRecord,
        PullRequestCopy,
        Reservation,
        Task,
    )


@runtime_checkable
class TaskStore(Protocol):
    """Where issues are kept: each one is a ``Task`` record."""

    def save_task(self, task: Task) -> None:
        """Persist a task, replacing any previous version of the same ID."""
        ...

    def get_task(self, task_id: str) -> Task | None:
        """Return the task with that ID, or None if it is not stored."""
        ...

    def all_tasks(self) -> list[Task]:
        """Return every task in the store, in no guaranteed order."""
        ...

    def ready_tasks(self, project_id: str) -> list[Task]:
        """Return the ready tasks for a project."""
        ...


@runtime_checkable
class AttemptStore(Protocol):
    """Where the attempts at an issue are kept."""

    def save_attempt(self, attempt: Attempt) -> None:
        """Persist an attempt, replacing any previous version of the same ID."""
        ...

    def get_attempt(self, attempt_id: str) -> Attempt | None:
        """Return the attempt with that ID, or None if it is not stored."""
        ...

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt recorded for a task, oldest first."""
        ...


@runtime_checkable
class ReservationStore(Protocol):
    """Where it is kept which worker holds an attempt right now."""

    def save_reservation(self, reservation: Reservation) -> None:
        """Persist the current reservation for an attempt, replacing the old one."""
        ...

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        """Return the current reservation for an attempt, or None."""
        ...

    def discard_reservation(self, attempt_id: str) -> None:
        """Drop the reservation for an attempt (a lock nothing holds)."""
        ...


@runtime_checkable
class EventStore(Protocol):
    """Where the append-only log of what happened is kept."""

    def append_event(self, event: Event) -> None:
        """Append an event to the append-only log."""
        ...

    def all_events(self) -> list[Event]:
        """Return every event in the log, oldest first."""
        ...

    def events_for_task(self, task_id: str) -> list[Event]:
        """Return every event recorded for a task, in order."""
        ...

    def latest_seq(self) -> int:
        """The highest event sequence number appended so far (0 when empty).

        The sequence number is the store's own monotonic order for the
        append-only log, so an observer can continue from where it stopped
        instead of re-reading the whole log (specification 8.2, A62: clients
        fetch events after the last sequence number after a disconnect).
        """
        ...

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """Events with a sequence number after ``after_seq``, oldest first.

        At most ``limit`` events are returned, so an observer refresh fetches a
        bounded number of rows no matter how long the history grows: the high
        water is the sequence number to pass as ``after_seq`` next time.
        """
        ...

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Return every event recorded for one attempt's run, in order.

        Each delivery attempt carries its own run identity (issue #193); this
        read returns only the events attributed to that attempt, so a task's
        retries never mix their trustworthy history. (Reconciled with #169's
        bounded observer reads: both live here.)
        """
        ...


@runtime_checkable
class SessionStore(Protocol):
    """Where the sessions that clients opened are kept."""

    def save_session(self, session: ClientSession) -> None:
        """Persist a client session, replacing any previous version of the same ID."""
        ...

    def get_session(self, session_id: str) -> ClientSession | None:
        """Return the stored client session, or None."""
        ...

    def sessions_for_actor(self, actor_id: str) -> list[ClientSession]:
        """Return every session registered for an actor, in creation order."""
        ...

    def sessions_for_role(self, role: str) -> list[ClientSession]:
        """Return every live (not revoked) session registered for a role.

        A role address resolves to its current sessions: the live client
        sessions that hold the role, in creation order. A revoked session is
        no longer a current member of the role (specification section 2 role
        rules), so it is excluded.
        """
        ...


@runtime_checkable
class WaitConditionStore(Protocol):
    """Where it is kept which CI result a task waits for."""

    def save_wait_condition(self, condition: CiWaitCondition) -> None:
        """Persist a wait condition, replacing any previous version for its task."""
        ...

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        """Return the stored wait condition for a task, or None."""
        ...


@runtime_checkable
class KnowledgeStore(Protocol):
    """Where the lessons learned from earlier work are kept."""

    def save_knowledge_record(self, record: KnowledgeRecord) -> None:
        """Persist a knowledge record, replacing any previous version of its ID."""
        ...

    def get_knowledge_record(self, record_id: str) -> KnowledgeRecord | None:
        """Return the knowledge record with that ID, or None."""
        ...

    def all_knowledge_records(self) -> list[KnowledgeRecord]:
        """Return every knowledge record in the store."""
        ...


@runtime_checkable
class Store(
    TaskStore,
    AttemptStore,
    ReservationStore,
    EventStore,
    SessionStore,
    WaitConditionStore,
    KnowledgeStore,
    Protocol,
):
    """Every kind of record together, for a caller that needs them all.

    It adds no operation of its own: a new one goes in the contract of the
    kind of record it reads or writes (issue #2916).
    """


@runtime_checkable
class GraphStore(Protocol):
    """Where the backlog's dependency graph is kept (issue #1249).

    Kept apart from :class:`Store` so the many store doubles need not grow;
    both real stores, in memory and PostgreSQL, offer it.
    """

    def save_dependency_graph(self, edges: Mapping[int, tuple[int, ...]]) -> None:
        """Replace the kept graph: each node with the nodes it waits on."""
        ...

    def load_dependency_graph(self) -> dict[int, tuple[int, ...]]:
        """The kept graph, empty when nothing was kept yet."""
        ...


@runtime_checkable
class BacklogStore(Protocol):
    """Where dev-org's own backlog is kept: whole tasks and every change to them.

    Kept apart from :class:`Store`, as the graph is, so the store doubles need
    not grow (issue #4286). A change row is only ever added, never changed.
    """

    def save_backlog_task(self, task: BacklogTask, *, by: str, at: datetime) -> BacklogChange | None:
        """Save a task and add a row for what changed; None when nothing did."""
        ...

    def get_backlog_task(self, task_id: str) -> BacklogTask | None:
        """The task with that ID as it stands now, or None."""
        ...

    def all_backlog_tasks(self) -> list[BacklogTask]:
        """Every task in the backlog, ordered by ID."""
        ...

    def backlog_changes(self) -> list[BacklogChange]:
        """Every kept change, in the order it was added."""
        ...


@runtime_checkable
class PullRequestStore(Protocol):
    """Where the copies to read of the tracker's pull requests are kept (issue #4289).

    A copy is replaced whole when the tracker's copy changed; no change rows
    are kept, since the tracker owns the pull request.
    """

    def save_pull_request(self, copy: PullRequestCopy) -> bool:
        """Save the copy; False when the store already held it as it is."""
        ...

    def get_pull_request(self, number: int) -> PullRequestCopy | None:
        """The copy of the pull request with that number, or None."""
        ...

    def all_pull_requests(self) -> list[PullRequestCopy]:
        """Every copied pull request, ordered by number."""
        ...


@runtime_checkable
class JournalStore(Protocol):
    """Where the operations journal is kept (issue #291).

    The journal lets a retry find an external operation it already made (a
    pull request opened) instead of making it twice. Both real stores offer
    it, and one contract suite proves they behave alike.
    """

    def save_operation(self, operation: dict[str, object]) -> None:
        """Record an operation under its ``operation_key``, replacing an older one."""
        ...

    def get_operation(self, operation_key: str) -> dict[str, object] | None:
        """The recorded operation for a key, or None."""
        ...

    def operations_of(self, operation: str) -> list[dict[str, object]]:
        """Every recorded operation of one kind."""
        ...


#: Dispatch order for the queue, most urgent first (specification section 1).
PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2}


@dataclass
class InMemoryStore:
    """A deterministic store for tests: nothing survives the process.

    ``attempts`` is keyed by attempt ID; ``reservations`` by attempt ID;
    ``events`` is an append-only list. All reads are consistent within a
    call because nothing is concurrent here.
    """

    tasks: dict[str, Task] = field(default_factory=dict)
    attempts: dict[str, Attempt] = field(default_factory=dict)
    reservations: dict[str, Reservation] = field(default_factory=dict)
    wait_conditions: dict[str, CiWaitCondition] = field(default_factory=dict)
    knowledge_records: dict[str, KnowledgeRecord] = field(default_factory=dict)
    sessions: dict[str, ClientSession] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    dependency_edges: dict[int, tuple[int, ...]] = field(default_factory=dict)
    operations: dict[str, dict[str, object]] = field(default_factory=dict)
    backlog_tasks: dict[str, BacklogTask] = field(default_factory=dict)
    backlog_change_rows: tuple[BacklogChange, ...] = ()
    pull_requests: dict[int, PullRequestCopy] = field(default_factory=dict)

    def save_pull_request(self, copy: PullRequestCopy) -> bool:
        """Save the copy of a pull request; False when it was already held as it is (issue #4289)."""
        if self.pull_requests.get(copy.number) == copy:
            return False
        self.pull_requests[copy.number] = copy.model_copy(deep=True)
        return True

    def get_pull_request(self, number: int) -> PullRequestCopy | None:
        """The copy of that pull request (a copy), or None."""
        found = self.pull_requests.get(number)
        return found.model_copy(deep=True) if found is not None else None

    def all_pull_requests(self) -> list[PullRequestCopy]:
        """Every copied pull request, ordered by number (copies)."""
        return [self.pull_requests[key].model_copy(deep=True) for key in sorted(self.pull_requests)]

    def save_backlog_task(self, task: BacklogTask, *, by: str, at: datetime) -> BacklogChange | None:
        """Save a task and add a row for what changed; the caller gets a copy (issue #4286)."""
        old = self.backlog_tasks.get(task.id)
        task = backlog_history.keeping_history(old, task)
        change = backlog_history.change_for(old, task, by=by, at=at)
        if change is None:
            return None
        self.backlog_tasks[task.id] = task.model_copy(deep=True)
        self.backlog_change_rows = (*self.backlog_change_rows, change)
        return change.model_copy(deep=True)

    def get_backlog_task(self, task_id: str) -> BacklogTask | None:
        """The task as it stands now (a copy), or None."""
        found = self.backlog_tasks.get(task_id)
        return found.model_copy(deep=True) if found is not None else None

    def all_backlog_tasks(self) -> list[BacklogTask]:
        """Every task in the backlog, ordered by ID (copies)."""
        return [self.backlog_tasks[key].model_copy(deep=True) for key in sorted(self.backlog_tasks)]

    def backlog_changes(self) -> list[BacklogChange]:
        """Every kept change, in the order it was added (copies)."""
        return [change.model_copy(deep=True) for change in self.backlog_change_rows]

    def save_operation(self, operation: dict[str, object]) -> None:
        """Record an operation under its key, as the PostgreSQL journal does."""
        key = str(operation.get("operation_key") or "")
        if not key:
            msg = "operation has no operation_key; cannot journal it"
            raise ValueError(msg)
        self.operations[key] = dict(operation)

    def get_operation(self, operation_key: str) -> dict[str, object] | None:
        """The recorded operation for a key (a copy), or None."""
        found = self.operations.get(operation_key)
        return dict(found) if found is not None else None

    def operations_of(self, operation: str) -> list[dict[str, object]]:
        """Every recorded operation of one kind (copies)."""
        return [dict(o) for o in self.operations.values() if o.get("operation") == operation]

    def save_dependency_graph(self, edges: Mapping[int, tuple[int, ...]]) -> None:
        """Replace the kept dependency graph (issue #1249)."""
        self.dependency_edges = {node: tuple(targets) for node, targets in edges.items()}

    def load_dependency_graph(self) -> dict[int, tuple[int, ...]]:
        """The kept dependency graph, a copy the caller may change."""
        return dict(self.dependency_edges)

    def save_task(self, task: Task) -> None:
        """Store a task under its ID."""
        self.tasks[task.id] = task

    def get_task(self, task_id: str) -> Task | None:
        """Return the stored task, or None."""
        return self.tasks.get(task_id)

    def all_tasks(self) -> list[Task]:
        """Return every stored task."""
        return list(self.tasks.values())

    def save_attempt(self, attempt: Attempt) -> None:
        """Store an attempt under its ID."""
        self.attempts[attempt.id] = attempt

    def get_attempt(self, attempt_id: str) -> Attempt | None:
        """Return the stored attempt, or None."""
        return self.attempts.get(attempt_id)

    def attempts_for_task(self, task_id: str) -> list[Attempt]:
        """Return every attempt stored for a task."""
        return [a for a in self.attempts.values() if a.task_id == task_id]

    def save_reservation(self, reservation: Reservation) -> None:
        """Store the reservation under its attempt ID, replacing the old one."""
        self.reservations[reservation.attempt_id] = reservation

    def get_reservation(self, attempt_id: str) -> Reservation | None:
        """Return the stored reservation, or None."""
        return self.reservations.get(attempt_id)

    def discard_reservation(self, attempt_id: str) -> None:
        """Drop the stored reservation for an attempt."""
        self.reservations.pop(attempt_id, None)

    def save_wait_condition(self, condition: CiWaitCondition) -> None:
        """Store a wait condition under its task ID, replacing the old one."""
        self.wait_conditions[condition.task_id] = condition

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        """Return the stored wait condition, or None."""
        return self.wait_conditions.get(task_id)

    def append_event(self, event: Event) -> None:
        """Append an event to the log."""
        self.events.append(event)

    def events_for_task(self, task_id: str) -> list[Event]:
        """Return every event stored for a task."""
        return [e for e in self.events if e.task_id == task_id]

    def latest_seq(self) -> int:
        """The highest insertion sequence number so far (0 when empty).

        The in-memory log assigns each event its 1-based insertion order, so
        the highest sequence is the size of the log.
        """
        return len(self.events)

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """Events appended after ``after_seq``, oldest first, at most ``limit``.

        Sequence numbers are the 1-based insertion order, so the event at
        index ``i`` has sequence ``i + 1``; only events whose sequence is
        strictly greater than ``after_seq`` are returned.
        """
        return [e for i, e in enumerate(self.events) if i + 1 > after_seq][:limit]

    def events_for_attempt(self, attempt_id: str) -> list[Event]:
        """Return every event stored for one attempt's run identity."""
        return [e for e in self.events if e.attempt_id == attempt_id]

    def save_session(self, session: ClientSession) -> None:
        """Store a client session under its ID (issue #96, A76)."""
        self.sessions[session.id] = session

    def get_session(self, session_id: str) -> ClientSession | None:
        """Return the stored client session, or None."""
        return self.sessions.get(session_id)

    def sessions_for_actor(self, actor_id: str) -> list[ClientSession]:
        """Every session registered for an actor, in creation order."""
        return sorted(
            (s for s in self.sessions.values() if s.actor_id == actor_id),
            key=lambda s: s.created_at,
        )

    def sessions_for_role(self, role: str) -> list[ClientSession]:
        """Every live session registered for a role, in creation order.

        A revoked session is no longer current for the role (specification
        section 2), so only non-revoked sessions resolve.
        """
        return sorted(
            (s for s in self.sessions.values() if s.role == role and not s.revoked),
            key=lambda s: s.created_at,
        )

    def all_events(self) -> list[Event]:
        """Return every stored event, oldest first (the whole append-only log)."""
        return list(self.events)

    def ready_tasks(self, project_id: str) -> list[Task]:
        """Return the ready tasks for a project, most urgent first.

        The client's highest-priority clarified work comes first (specification
        section 1; acceptance test A03): tasks are ordered by priority, with the
        earliest-created task first among equal priority so the ordering is
        stable.
        """
        ready = [t for t in self.tasks.values() if t.project_id == project_id and t.status == "Ready"]
        ready.sort(key=lambda t: (PRIORITY_ORDER.get(t.priority, 3), t.created_at))
        return ready

    def save_knowledge_record(self, record: KnowledgeRecord) -> None:
        """Store a knowledge record under its ID."""
        self.knowledge_records[record.id] = record

    def get_knowledge_record(self, record_id: str) -> KnowledgeRecord | None:
        """Return the stored knowledge record, or None."""
        return self.knowledge_records.get(record_id)

    def all_knowledge_records(self) -> list[KnowledgeRecord]:
        """Return every stored knowledge record."""
        return list(self.knowledge_records.values())
