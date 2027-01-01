"""CI waiting: hold a task at a concrete CI wait condition and wake it once.

Implements issue #10 on top of the task lifecycle (section 5): a worker
ends its session while CI runs, a durable wait condition records what is
expected and for which code version, cheap reconciliation finds lost
events, and waking creates at most one continuation (A02). Completing
without model calls when every criterion is machine-checkable is the
lifecycle's job; this module supplies the CI-specific pieces.

Epic #198 (t-GH-256) adds the result policy: a green result is ready for
merge; a red result allows one automatic retry by the implementer within
budget, and a second red result makes the wait stuck — the PR becomes a
draft, the issue goes back to the queue one priority step lower with a
note, and the flow / status view lists it as stuck. Every resolved result
is both an event and an issue comment (notifier), so the outcome survives
the engine and is visible on the board.

The wait condition is durable state (section 10.1). The waiter reaches it
through :class:`CiWaitRecords`, the small contract for CI waits, their
issues (tasks) and events, so any store that offers those few operations,
a later PostgreSQL adapter included, persists it like everything else. The
core chooses the *outcome* from the check state and the retry budget, and
knows only the notifier contract for the board comment and the lifecycle
for the task move — never how a specific board, Git, or CI system works
(ADR-DEV-012).
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from dev_org.foundation.state.models import CiWaitCondition, Event
from dev_org.model.board.lifecycle import IN_PROGRESS, READY

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Task
    from dev_org.model.board.lifecycle import TaskLifecycle

#: Automatic retries a red result is allowed before the wait is stuck.
MAX_AUTOMATIC_RETRY = 1

#: The outcomes a resolved result can produce (section 5 + t-GH-256).
READY_FOR_MERGE = "ready_for_merge"
RETRY = "retry"
STUCK = "stuck"

Priority = Literal["P0", "P1", "P2"]


@runtime_checkable
class CiAdapter(Protocol):
    """The CI status contract (section 4): what a check run reports."""

    def check_status(self, *, repo: str, sha: str, check_name: str) -> dict[str, object]:
        """Return the current status of one check for a commit sha."""
        ...


@runtime_checkable
class CiNotifier(Protocol):
    """The board-comment contract: how a result is reported back to the issue.

    The core depends on this contract, never on a concrete board adapter
    (ADR-DEV-012). The caller wires the concrete implementation.
    """

    def comment(self, *, task_id: str, body: str) -> None:
        """Post ``body`` as a comment on the task's board issue."""
        ...


class CiWaitRecords(Protocol):
    """The stored records a wait uses: its condition, its task, and events.

    The waiter asks for these operations only, so a change to any other
    stored record does not reach it. This is the whole contract the waiter
    takes: the CI wait records and the issue (task) records, plus the event
    log. Nothing else a store offers is used here.
    """

    def get_wait_condition(self, task_id: str) -> CiWaitCondition | None:
        """Return the stored wait condition for a task, or None."""
        ...

    def save_wait_condition(self, condition: CiWaitCondition) -> None:
        """Persist a wait condition, replacing any previous version for its task."""
        ...

    def get_task(self, task_id: str) -> Task | None:
        """Return the task with that ID, or None if it is not stored."""
        ...

    def save_task(self, task: Task) -> None:
        """Persist a task, replacing any previous version of the same ID."""
        ...

    def append_event(self, event: Event) -> None:
        """Append an event to the append-only log."""
        ...


def _lower_priority(priority: str) -> Priority:
    """The priority one step lower, with P2 as the floor."""
    order: dict[str, Priority] = {"P0": "P1", "P1": "P2", "P2": "P2"}
    return order.get(priority, "P2")


class CiWaiter:
    """Hold tasks at a CI wait condition and reconcile them cheaply.

    ``store`` is a :class:`CiWaitRecords`: the CI wait and issue (task)
    records, with the event log, and nothing more; ``lifecycle`` moves
    the task; the ``ci`` adapter reports check status. Reconciliation is
    cheap by design: it asks the adapter only about the waiting check/sha,
    read from the stored condition. ``notifier`` (when given) posts the
    result back to the issue as a comment.
    """

    def __init__(
        self,
        *,
        lifecycle: TaskLifecycle,
        ci: CiAdapter,
        store: CiWaitRecords,
        notifier: CiNotifier | None = None,
    ) -> None:
        """Bind the waiter to the lifecycle, a CI adapter, and the records it uses."""
        self.lifecycle = lifecycle
        self.ci = ci
        self.store = store
        self.notifier = notifier

    def wait_for_ci(self, *, task: Task, repo: str, sha: str, check_name: str, next_action: str) -> None:
        """Record the concrete CI wait condition and put the task in Waiting.

        The wait condition carries the sha so a later result is only trusted
        when it belongs to the same code version. An existing condition for
        the task is carried forward (the retry budget is preserved) rather
        than overwritten, so a retry on a new sha still counts its spent
        automatic retry. A delivery that is re-picked *after* it was stuck
        starts a fresh retry budget (a retry never sets ``stuck``, so this
        cannot reset a retry that is still in flight).
        """
        existing = self.store.get_wait_condition(task.id)
        if existing is not None:
            if existing.stuck:
                # A fresh re-pick after a stuck delivery gets a new budget.
                existing.retry_count = 0
                existing.stuck = False
                existing.note = None
            condition = existing.model_copy(
                update={
                    "repo": repo,
                    "sha": sha,
                    "check_name": check_name,
                    "next_action": next_action,
                    "resolved": False,
                    "result": None,
                }
            )
        else:
            condition = CiWaitCondition(
                id=f"wait-{task.id}",
                task_id=task.id,
                repo=repo,
                sha=sha,
                check_name=check_name,
                next_action=next_action,
            )
        self.store.save_wait_condition(condition)
        # Only move to Waiting when the task is actually in progress; a retry
        # continues an already-waiting run, just updating the awaited sha.
        if task.status == IN_PROGRESS:
            self.lifecycle.wait(task, wait_condition=f"ci:{repo}:{sha}:{check_name}", next_action=next_action)

    def reconcile(self, *, task_id: str) -> str | None:
        """Poll the adapter for the stored condition's check and wake once.

        The sha and check are read from the stored condition, not from the
        caller: polling always concerns the commit we are waiting on. Returns
        the resolved state when the wait resolved (``success``/``failure``),
        or None while still pending.
        """
        condition = self.store.get_wait_condition(task_id)
        if condition is None or condition.resolved:
            return None

        status = self.ci.check_status(
            repo=condition.repo,
            sha=condition.sha,
            check_name=condition.check_name,
        )
        state = status.get("state")
        if state not in ("success", "failure"):
            return None  # still pending; reconcile again later

        return self._resolve(task_id=task_id, state=state)

    def on_event(self, *, task_id: str, event_sha: str, event_state: str) -> str | None:
        """Handle an incoming CI event with its own sha and result.

        A webhook carries the commit it ran on; the event is only trusted when
        its sha matches the stored condition's sha. A result for a different
        code version must not wake this wait.
        """
        condition = self.store.get_wait_condition(task_id)
        if condition is None or condition.resolved:
            return None
        if condition.sha != event_sha:
            return None  # result belongs to a different code version

        if event_state not in ("success", "failure"):
            return None
        return self._resolve(task_id=task_id, state=event_state)

    def apply_result(self, *, task_id: str, state: str) -> str | None:
        """Apply a resolved state and return the typed outcome.

        ``ready_for_merge`` (green), ``retry`` (red, one automatic retry
        remains), ``stuck`` (red after retry), or None if there is nothing
        to resolve.
        """
        condition = self.store.get_wait_condition(task_id)
        if condition is None or condition.resolved:
            return None
        if state not in ("success", "failure"):
            return None
        self._resolve(task_id=task_id, state=state)
        return self.outcome(task_id)

    def outcome(self, task_id: str) -> str | None:
        """The typed outcome of a resolved wait, or the outstanding action.

        ``ready_for_merge`` for green, ``retry`` while a red wait still has
        an automatic retry that has not run, ``stuck`` once red after the
        retry, or None when nothing is decided yet.
        """
        condition = self.store.get_wait_condition(task_id)
        if condition is None or not condition.resolved:
            return None
        if condition.result == "success":
            return READY_FOR_MERGE
        if condition.stuck:
            return STUCK
        return RETRY

    def _resolve(self, *, task_id: str, state: str) -> str | None:
        """Resolve the stored condition, produce an event and a comment, and decide the outcome.

        Returns the raw resolved state for the ``reconcile``/``on_event``
        callers (backwards compatible); the outcome is read through
        :meth:`outcome`.
        """
        condition = self.store.get_wait_condition(task_id)
        if condition is None or condition.resolved:
            return None
        condition.resolved = True
        condition.result = state
        task = self.store.get_task(task_id)

        if state == "success":
            self.store.save_wait_condition(condition)
            if task is not None:
                self.lifecycle.wake(task, event_key=f"ci:{condition.sha}:{condition.check_name}:success")
            self._record(task, condition, READY_FOR_MERGE, "CI is green; the change is ready for merge.")
            return state

        # A red result.
        if condition.retry_count < MAX_AUTOMATIC_RETRY:
            condition.retry_count += 1
            condition.note = "CI red: one automatic retry by the implementer remains within budget."
            self.store.save_wait_condition(condition)
            self._record(task, condition, RETRY, condition.note)
            return state

        # Still red after the automatic retry: the wait is stuck.
        condition.stuck = True
        condition.note = (
            "CI still red after one automatic retry: the PR becomes a draft, "
            "the issue returns to the queue one priority step lower."
        )
        self.store.save_wait_condition(condition)
        if task is not None:
            task.priority = _lower_priority(task.priority)
            task.status = READY  # back to the queue, one step lower
            self.store.save_task(task)
        self._record(task, condition, STUCK, condition.note)
        return state

    def _record(self, task: Task | None, condition: CiWaitCondition, outcome: str, note: str) -> None:
        """Record the result as an event and, when a notifier is bound, an issue comment.

        The event survives the engine; the comment is visible on the board,
        so the outcome is never silent.
        """
        if task is not None:
            self.store.append_event(
                Event(
                    id=f"event-ci-{uuid.uuid4().hex[:12]}",
                    event_type="ci.result",
                    organization_id=task.organization_id,
                    project_id=task.project_id,
                    task_id=task.id,
                    source="core",
                    occurred_at=self.lifecycle.clock(),
                    recorded_at=self.lifecycle.clock(),
                    payload={
                        "state": condition.result,
                        "outcome": outcome,
                        "sha": condition.sha,
                        "check_name": condition.check_name,
                        "note": note,
                    },
                )
            )
        if self.notifier is not None:
            self.notifier.comment(task_id=condition.task_id, body=f"[dev-org] CI {condition.result}: {note}")

    def pending(self, task_id: str) -> CiWaitCondition | None:
        """The unresolved wait condition for a task, or None."""
        condition = self.store.get_wait_condition(task_id)
        return None if condition is None or condition.resolved else condition

    def status_view(self, task_id: str) -> dict[str, str | bool | int]:
        """A status view: the blockage and the next expected event.

        The flow / board surfaces read this: a live wait names the check it
        is blocked on, and a stuck wait lists the task as stuck with its
        note and how many retries were spent.
        """
        condition = self.store.get_wait_condition(task_id)
        if condition is None:
            return {"blockage": "none", "next_expected_event": "none", "stuck": False}
        if not condition.resolved:
            return {
                "blockage": f"waiting on CI check {condition.check_name}",
                "next_expected_event": f"CI result for sha {condition.sha}",
                "next_action": condition.next_action,
                "stuck": False,
                "retry_count": condition.retry_count,
            }
        if condition.stuck:
            return {
                "blockage": "stuck; CI red after retry",
                "next_expected_event": "requeued one priority lower",
                "stuck": True,
                "retry_count": condition.retry_count,
                "note": condition.note or "",
            }
        return {
            "blockage": "resolved",
            "next_expected_event": "none",
            "stuck": False,
            "result": condition.result or "",
            "retry_count": condition.retry_count,
        }
