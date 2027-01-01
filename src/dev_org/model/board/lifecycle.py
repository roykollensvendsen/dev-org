"""Task lifecycle: the authoritative state machine for one issue.

This is the core of issue #5, following the operational states in section 5
of the specification: Ready, In progress, Waiting, Ready for reprocessing,
Completed, Paused or ended. A task has a stable ID; an execution attempt is
one run; a reservation gives time-limited ownership with an ownership
number and a fencing token.

The lifecycle is deterministic and takes the records it uses
(``LifecycleRecords``, issue #2949) and a clock, so the tests can run it
against the in-memory store with a simulated clock and a simulated worker.
Publishing and model calls are simulated here; the real
gateway and model access are later issues.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from dev_org.foundation.state.models import Attempt, Event, Reservation, Task
from dev_org.foundation.state.store import AttemptStore, EventStore, ReservationStore, TaskStore
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL as LABEL_NEEDS_HUMAN
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL as LABEL_NEEDS_SPLIT
from dev_org.model.names.labels import PARTIAL_LABEL as LABEL_PARTIAL
from dev_org.model.results.junit_results import skip_reason
from dev_org.model.results.verdicts import (
    document_evidence_line,
    named_document,
    skipped_here_line,
    unchanged_passed_line,
    unreported_line,
)

#: Operational states from section 5.
READY = "Ready"
IN_PROGRESS = "In progress"
WAITING = "Waiting"
READY_FOR_REPROCESSING = "Ready for reprocessing"
COMPLETED = "Completed"
PAUSED_OR_ENDED = "Paused or ended"

#: Attempt statuses.
RUNNING = "running"
WAITING_ATTEMPT = "waiting"
COMPLETED_ATTEMPT = "completed"

Clock = Callable[[], datetime]

# -- the one outcome record of an attempt end (GIT-R14, GIT-R15, GIT-R19) ----
#
# An attempt end leaves GitHub in exactly one state. The record below is the
# single source every part of that state is derived from: whether the pull
# request is a draft, which labels it carries, which criterion boxes are
# ticked, and (in the delivery runner, which renders them) the status line
# and the last line. Because all of them are read off this one record, they
# cannot disagree the way a merged pull request once did when it said
# "complete" while listing every criterion as not done.

# The label names stand in dev_org.core.labels (imported above as
# LABEL_PARTIAL, LABEL_NEEDS_SPLIT and LABEL_NEEDS_HUMAN, the names callers
# already use): partial says the delivery is not complete, needs:split says
# the work ran out of time and the issue must be split, needs:human says the
# pull request waits on the operator. They are part of the GitHub state an
# attempt end leaves (GIT-R19), derived from the outcome record below.

#: The outcome kinds an attempt end can leave behind (GIT-R19).
OUTCOME_COMPLETE = "complete"
OUTCOME_PARTIAL = "partial"
OUTCOME_FAILED = "failed"
OUTCOME_STOPPED = "stopped"


@dataclass(frozen=True)
class CriterionEvidence:
    """One acceptance criterion and the one evidence line under it (GIT-R14)."""

    n: int
    text: str
    evidence: str

    @property
    def ticked(self) -> bool:
        """A box is ticked only when its evidence line starts ``Checked:``."""
        return self.evidence.startswith("Checked:")


@dataclass(frozen=True)
class AttemptOutcome:
    """The single record of how an attempt ended (GIT-R15).

    ``kind`` is one of the ``OUTCOME_*`` states, ``evidence`` holds one
    ``CriterionEvidence`` per criterion, and ``checks_failed`` says the local
    checks failed as a whole. Everything else -- complete, draft, labels,
    and whether the pull request may leave draft -- is derived from these
    fields, never stored separately, so a record cannot say complete while
    its own evidence says otherwise.
    """

    kind: str
    evidence: tuple[CriterionEvidence, ...] = ()
    partial_reason: str = ""
    checks_failed: bool = False

    @property
    def all_checked(self) -> bool:
        """Every criterion has a ``Checked:`` evidence line (and there is one)."""
        return bool(self.evidence) and all(item.ticked for item in self.evidence)

    @property
    def complete(self) -> bool:
        """Complete means the closing state with every criterion checked.

        An issue naming no criteria has nothing to check against, so its
        completeness rests on the checks and the budget alone, as before.
        """
        return (
            self.kind == OUTCOME_COMPLETE
            and not self.checks_failed
            and all(item.ticked for item in self.evidence)
        )

    @property
    def draft(self) -> bool:
        """Anything not complete is a draft; it must not merge as finished."""
        return not self.complete

    @property
    def labels(self) -> tuple[str, ...]:
        """The labels of the GitHub state this outcome leaves (GIT-R19)."""
        if self.complete:
            return ()
        labels = [LABEL_PARTIAL]
        if self.kind == OUTCOME_PARTIAL:
            labels.append(LABEL_NEEDS_SPLIT)
        elif self.kind == OUTCOME_STOPPED:
            labels.append(LABEL_NEEDS_HUMAN)
        return tuple(labels)

    @property
    def may_take_out_of_draft(self) -> bool:
        """Only dev-org's own record may take its pull request out of draft.

        A person clearing the draft on GitHub changes nothing here: the
        decision reads this record, never the pull request's draft flag,
        and only a complete record allows the step (GIT-R20).
        """
        return self.complete


def attempt_outcome(
    *,
    evidence: tuple[CriterionEvidence, ...] = (),
    partial_reason: str = "",
    checks_failed: bool = False,
    stopped: bool = False,
) -> AttemptOutcome:
    """Decide the one outcome record an attempt end leaves (GIT-R15, GIT-R19).

    Running out of time is always partial, even with every criterion
    checked. Otherwise a failed local check, or any criterion that is not
    ``Checked``, is failed. What is left is complete.
    """
    if stopped:
        kind = OUTCOME_STOPPED
    elif partial_reason:
        kind = OUTCOME_PARTIAL
    elif checks_failed or (evidence and not all(item.ticked for item in evidence)):
        kind = OUTCOME_FAILED
    else:
        kind = OUTCOME_COMPLETE
    return AttemptOutcome(
        kind=kind,
        evidence=tuple(evidence),
        partial_reason=partial_reason,
        checks_failed=checks_failed,
    )


def criterion_evidence(  # noqa: PLR0913 - each flag is one read the caller already made (GIT-R14)
    n: int,
    text: str,
    *,
    report_present: bool,
    named_test: str | None,
    junit_present: bool,
    test_result: str | None,
    test_changed: bool,
    local_checks_passed: bool,
    read_file: Callable[[str], str | None] | None = None,
) -> CriterionEvidence:
    """Write the one evidence line under a criterion (GIT-R14).

    The caller has already read the engine's report and the local checks'
    JUnit results: ``named_test`` is the test the report names for this
    criterion, ``test_result`` is ``passed`` or ``failed`` when that test
    stands in the results, and ``test_changed`` says the branch changed a
    line inside it. The line shows the test's name, the part after ``::``.
    A test the branch left alone that still passed in the local run stands
    on main already and proves its criterion, and its line says it passed
    unchanged on this branch (issue #1603, issue #1689); one the run did not find is
    "not found" (t-GH-1290), unless the branch changes it: then the local
    run skipped it without a trace, and CI decides (issue #1589).

    When the report names a file and a quoted phrase instead of a test, and
    ``read_file`` reads a file at the branch head, the file's text is the
    evidence: the phrase must stand in it (t-GH-1265).
    """
    if not report_present:
        line = "Unknown: the engine left no report."
    elif not named_test:
        line = "Not met: no evidence was named."
    elif (read := _document_line(named_test, read_file, local_checks_passed=local_checks_passed)) is not None:
        line = read
    elif not junit_present:
        line = "Unknown: the checks name no tests."
    else:
        line = _test_line(
            named_test.partition("::")[2] or named_test,
            test_result,
            test_changed=test_changed,
            local_checks_passed=local_checks_passed,
        )
    return CriterionEvidence(n=n, text=text, evidence=line)


def _document_line(
    named: str, read_file: Callable[[str], str | None] | None, *, local_checks_passed: bool
) -> str | None:
    """The line for a named file and phrase, or None when a test is named or no file can be read."""
    if read_file is None:
        return None
    document = named_document(named)
    if document is None:
        return None
    content = read_file(document.path)
    return document_evidence_line(document, content, local_checks_passed=local_checks_passed)


def _test_line(shown: str, test_result: str | None, *, test_changed: bool, local_checks_passed: bool) -> str:
    """The line for a named test, from what the local run's results say about it."""
    if test_result is None:
        return unreported_line(shown, changed_on_branch=test_changed)
    if test_result == "failed":
        return f"Not met: `{shown}` failed."
    reason = skip_reason(test_result)
    if reason is not None:
        return skipped_here_line(shown, reason)
    return _passed_line(shown, test_changed=test_changed, local_checks_passed=local_checks_passed)


def _passed_line(shown: str, *, test_changed: bool, local_checks_passed: bool) -> str:
    """The line for a named test that passed: claimed only, while another local check fails."""
    if not local_checks_passed:
        return f"Claimed: `{shown}` passed; the checks did not."
    if not test_changed:
        return unchanged_passed_line(shown)
    return f"Checked: `{shown}` passed."


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class LifecycleRecords(TaskStore, AttemptStore, ReservationStore, EventStore, Protocol):
    """The records a task's life is kept in: issues, attempts, reservations and events."""


class TaskLifecycle:
    """Drive one task through its operational states.

    ``clock`` is injectable so a test can advance time without sleeping; the
    default is the real UTC clock. ``now`` is read once per public call so a
    test controls the moment each transition happens.
    """

    def __init__(self, store: LifecycleRecords, clock: Clock = _utc_now) -> None:
        """Bind the lifecycle to the records it uses and a clock; the clock is injectable."""
        self.store = store
        self.clock = clock
        self._ownership = itertools.count(1)

    # -- transitions ---------------------------------------------------

    def dispatch(
        self,
        task: Task,
        *,
        worker_id: str = "worker-1",
        role: str = "worker",
        agent_id: str | None = None,
    ) -> Reservation:
        """Move a ready task to in progress and reserve it for a worker.

        ``worker_id`` is injectable so a candidate can run under its own
        identity (issue #36, A43) instead of the active worker's; the
        default keeps the existing behaviour for ordinary work. ``role`` and
        ``agent_id`` name who runs this attempt (issue #97): the role is a
        shared responsibility and the agent is the specific worker, defaulted
        to the pre-identity behaviour (worker/worker-1) unless the caller
        names them.
        """
        if task.status != READY:
            msg = f"cannot dispatch a task in state {task.status}"
            raise ValueError(msg)
        attempt = Attempt(
            id=_new_id("attempt"),
            task_id=task.id,
            role=role,
            agent_id=agent_id or worker_id,
        )
        reservation = Reservation(
            id=_new_id("reservation"),
            attempt_id=attempt.id,
            worker_id=worker_id,
            ownership_number=next(self._ownership),
            fencing_token=_new_id("token"),
            lease_expires_at=self.clock() + timedelta(minutes=30),
        )
        task.status = IN_PROGRESS
        self.store.save_task(task)
        self.store.save_attempt(attempt)
        self.store.save_reservation(reservation)
        self.store.append_event(
            Event(
                id=_new_id("event"),
                event_type="task.dispatched",
                organization_id=task.organization_id,
                project_id=task.project_id,
                task_id=task.id,
                attempt_id=attempt.id,
                source="core",
                occurred_at=self.clock(),
                recorded_at=self.clock(),
            )
        )
        return reservation

    def wait(self, task: Task, *, wait_condition: str, next_action: str) -> None:
        """Move an in-progress task to waiting, preserving the next action."""
        if task.status != IN_PROGRESS:
            msg = f"cannot wait from state {task.status}"
            raise ValueError(msg)
        task.status = WAITING
        self.store.save_task(task)
        self.store.append_event(
            Event(
                id=_new_id("event"),
                event_type="task.waiting",
                organization_id=task.organization_id,
                project_id=task.project_id,
                task_id=task.id,
                source="core",
                occurred_at=self.clock(),
                recorded_at=self.clock(),
                payload={"wait_condition": wait_condition, "next_action": next_action},
            )
        )

    def wake(self, task: Task, *, event_key: str) -> None:
        """Wake a waiting task, creating at most one continuation per event.

        A repeated ``event_key`` must not create a second logical
        continuation: the event log records what was already processed, and
        the task moves to ready-for-reprocessing only once per key.
        """
        if task.status != WAITING:
            return  # not waiting: nothing to wake
        already = any(
            e.event_type == "task.reprocessing" and e.idempotency_key == event_key
            for e in self.store.events_for_task(task.id)
        )
        if already:
            return
        task.status = READY_FOR_REPROCESSING
        self.store.save_task(task)
        self.store.append_event(
            Event(
                id=_new_id("event"),
                event_type="task.reprocessing",
                organization_id=task.organization_id,
                project_id=task.project_id,
                task_id=task.id,
                source="core",
                occurred_at=self.clock(),
                recorded_at=self.clock(),
                idempotency_key=event_key,
            )
        )

    def continue_(
        self,
        task: Task,
        *,
        worker_id: str = "worker-1",
        role: str = "worker",
        agent_id: str | None = None,
    ) -> Reservation:
        """Create one continuation from ready-for-reprocessing to in progress.

        ``role`` and ``agent_id`` name who runs the continuation (issue
        #97); a handover passes the receiving worker's identity, and the
        defaults keep the pre-identity behaviour.
        """
        if task.status != READY_FOR_REPROCESSING:
            msg = f"cannot continue from state {task.status}"
            raise ValueError(msg)
        attempt = Attempt(
            id=_new_id("attempt"),
            task_id=task.id,
            role=role,
            agent_id=agent_id or worker_id,
        )
        reservation = Reservation(
            id=_new_id("reservation"),
            attempt_id=attempt.id,
            worker_id=worker_id,
            ownership_number=next(self._ownership),
            fencing_token=_new_id("token"),
            lease_expires_at=self.clock() + timedelta(minutes=30),
        )
        task.status = IN_PROGRESS
        self.store.save_task(task)
        self.store.save_attempt(attempt)
        self.store.save_reservation(reservation)
        return reservation

    def complete(self, task: Task) -> None:
        """Mark a task completed once its agreed criteria are met."""
        task.status = COMPLETED
        self.store.save_task(task)
        self.store.append_event(
            Event(
                id=_new_id("event"),
                event_type="task.completed",
                organization_id=task.organization_id,
                project_id=task.project_id,
                task_id=task.id,
                source="core",
                occurred_at=self.clock(),
                recorded_at=self.clock(),
            )
        )

    # -- ownership and publishing --------------------------------------

    def can_publish(self, reservation: Reservation, *, ownership_number: int) -> bool:
        """Only the active, unexpired owner may publish (section 5, A05).

        A stale owner has an expired lease or a lower ownership number, and
        is rejected. An expired reservation can be taken over: a new dispatch
        issues a higher ownership number and a new fencing token.
        """
        current = self.store.get_reservation(reservation.attempt_id)
        if current is None or current.fencing_token != reservation.fencing_token:
            return False
        if self.clock() >= current.lease_expires_at:
            return False
        return ownership_number == current.ownership_number

    def take_over(self, task: Task, *, worker_id: str = "worker-1") -> Reservation:
        """Re-dispatch after an expired lease: new owner, higher number.

        ``worker_id`` is injectable so a take-over can name the new node
        (issue #51, A65) instead of the default worker.
        """
        if task.status != IN_PROGRESS:
            msg = f"cannot take over a task in state {task.status}"
            raise ValueError(msg)
        attempt = self.store.attempts_for_task(task.id)[-1]
        reservation = Reservation(
            id=_new_id("reservation"),
            attempt_id=attempt.id,
            worker_id=worker_id,
            ownership_number=next(self._ownership),
            fencing_token=_new_id("token"),
            lease_expires_at=self.clock() + timedelta(minutes=30),
        )
        self.store.save_reservation(reservation)
        return reservation

    # -- queue ---------------------------------------------------------

    def next_ready(self, project_id: str) -> Task | None:
        """The next ready task, or None. An empty queue calls no models."""
        ready = self.store.ready_tasks(project_id)
        return ready[0] if ready else None
