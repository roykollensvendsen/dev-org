"""Worker message channel: questions, answers, and handover on the event log.

Issue #99 (acceptance test A53): two workers with different roles send
questions, answers, and a handover through the organization's channel,
tied to the task's event log — never through an engine's conversation
history (ADR-DEV-008).

Design:

- The durable record is the task's event log (A53: messages appear on the
  task's timeline). Each message is an append-only event
  (``task.question``, ``task.answer``, ``task.handover.request``) with the
  sender's and recipient's role in the payload and a ``causation_id``
  threading an answer back to its question.
- Delivery state (queued -> available -> received -> processed) and
  idempotency live in the existing ``MessageInbox`` (state/messages.py,
  issues #13/A23/A54): a duplicate message id is one logical processing,
  and a wrong recipient gets nothing. The channel composes the inbox with
  the event log rather than reimplementing either.
- Delivering to a running session goes through the engine adapter's
  ``deliver_message`` contract (section 4.1) — never a second ACP
  connection here. Each engine delivers on its own supported surface
  (OpenCode via steer, Claude Code via cross-session messaging, Codex
  refuses until its queue surface is qualified). A delivery failure never
  fails the channel, because the event is the record.
- A handover through the channel is the basis for the next worker's
  continuation: it writes ``task.handover.request`` and delegates to the
  handover service, which continues from the organization's checkpoint
  (ADR-DEV-008). The receiving engine is the caller's choice
  (ADR-DEV-012). The channel never changes ownership or mandate by itself.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state.messages import Message, MessageInbox
from dev_org.foundation.state.models import Checkpoint, Event

if TYPE_CHECKING:
    from dev_org.core.delivery.attempts.handover import HandoverService
    from dev_org.foundation.state.models import Task
    from dev_org.model.contracts.adapter_contracts.engine import AgentAdapter


class MessageEvents(Protocol):
    """The event operations the channel uses, and nothing else from the store."""

    def append_event(self, event: Event) -> None:
        """Append an event to the append-only log."""

    def events_for_task(self, task_id: str) -> list[Event]:
        """Every event recorded for a task, in order."""
        ...


class MessageSink(Protocol):
    """The surface a message is delivered through (the engine contract).

    Matches ``AgentAdapter.deliver_message`` (section 4.1): the message is
    delivered tied to the task, distinct from a result. The channel never
    names an engine here; the caller supplies the adapter that owns the
    engine's delivery surface.
    """

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Deliver a message tied to the task, distinct from a result."""


def _new_id(prefix: str) -> str:
    """A stable, unique id for a message or event."""
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class MessageChannel:
    """The organization's worker-to-worker channel over the event log.

    ``store`` is the authoritative event log; ``inbox`` is the delivery-state
    journal (a fresh one per process, or a durable one when supplied);
    ``sink`` is the engine adapter whose ``deliver_message`` carries a
    message to a running session (the caller chooses the engine, per
    ADR-DEV-012); ``handover`` carries a handover request to the checkpoint
    (ADR-DEV-008).
    """

    def __init__(
        self,
        *,
        store: MessageEvents,
        inbox: MessageInbox | None = None,
        sink: MessageSink | None = None,
        handover: HandoverService | None = None,
    ) -> None:
        """Bind the channel to the log, the inbox, the sink, and the handover."""
        self.store = store
        self.inbox = inbox or MessageInbox()
        self.sink = sink
        self.handover = handover

    def ask(  # noqa: PLR0913 - every parameter is an explicit, caller-chosen input to a question
        self,
        *,
        task: Task,
        from_role: str,
        to_role: str,
        text: str,
        message_id: str | None = None,
        sender_node: str | None = None,
        recipient_node: str | None = None,
    ) -> Event:
        """Send a question from one role to another; return the event.

        The question is admitted to the inbox (a duplicate message id is one
        logical message, A23) and appended to the task's event log (A53),
        then delivered to the recipient's session through the sink when one
        is supplied. A delivery failure never fails the channel.

        ``sender_node`` and ``recipient_node`` name the node each session
        runs on (the durable lease each side acts under, issue #200); they
        are recorded on the message and on the durable event so a
        cross-engine/cross-node exchange is measurable, not assumed.
        """
        mid = message_id or _new_id("msg")
        self._admit(
            task=task,
            message_id=mid,
            sender=from_role,
            recipient=to_role,
            kind="question",
            text=text,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )
        event = self._append(
            task=task,
            kind="question",
            sender=from_role,
            recipient=to_role,
            text=text,
            message_id=mid,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )
        self._deliver(event=event, recipient=to_role, text=text)
        return event

    def answer(  # noqa: PLR0913 - every parameter is an explicit part of a threaded reply
        self,
        *,
        task: Task,
        from_role: str,
        to_role: str,
        text: str,
        question_id: str,
        message_id: str | None = None,
        sender_node: str | None = None,
        recipient_node: str | None = None,
    ) -> Event:
        """Answer a question; the reply threads back to its question.

        ``question_id`` is the question message id, carried as the answer's
        ``causation_id`` so the traceable thread (A53) is explicit.
        ``sender_node``/``recipient_node`` record the node each session runs
        on (issue #200), as in ``ask``.
        """
        mid = message_id or _new_id("msg")
        self._admit(
            task=task,
            message_id=mid,
            sender=from_role,
            recipient=to_role,
            kind="answer",
            text=text,
            reply_to=question_id,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )
        event = self._append(
            task=task,
            kind="answer",
            sender=from_role,
            recipient=to_role,
            text=text,
            message_id=mid,
            reply_to=question_id,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )
        self._deliver(event=event, recipient=to_role, text=text)
        return event

    def hand_over(  # noqa: PLR0913 - every parameter is an explicit, caller-chosen input to a handover
        self,
        *,
        task: Task,
        from_role: str,
        to_role: str,
        text: str,
        engine: AgentAdapter,
        engine_name: str,
        checkpoint: Checkpoint | None = None,
        message_id: str | None = None,
        sender_node: str | None = None,
        recipient_node: str | None = None,
    ) -> str:
        """Request a handover through the channel; return the new attempt id.

        Writes ``task.handover.request`` on the task's log, then delegates
        to the handover service, which continues from the organization's
        checkpoint (ADR-DEV-008). The receiving engine is the caller's
        choice (ADR-DEV-012): the channel never names an engine. The
        handover's continuation is the basis for the next worker; the
        channel itself only records the request.
        """
        mid = message_id or _new_id("msg")
        self._admit(
            task=task,
            message_id=mid,
            sender=from_role,
            recipient=to_role,
            kind="handover",
            text=text,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )
        self._append(
            task=task,
            kind="handover",
            sender=from_role,
            recipient=to_role,
            text=text,
            message_id=mid,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )
        if self.handover is None:
            return ""
        return self.handover.hand_over(
            task=task,
            checkpoint=checkpoint or self._checkpoint(task),
            engine=engine,
            engine_name=engine_name,
            role=to_role,
            agent_id=to_role,
        )

    def messages(self, task_id: str) -> list[Event]:
        """Every channel message for a task, oldest first (the thread)."""
        return [
            e
            for e in self.store.events_for_task(task_id)
            if e.event_type in ("task.question", "task.answer", "task.handover.request")
        ]

    def states(self, message_id: str) -> list[str]:
        """The delivery states recorded for a message, in order (A23)."""
        return self.inbox.states(message_id)

    def _admit(  # noqa: PLR0913 - one explicit field per message column
        self,
        *,
        task: Task,
        message_id: str,
        sender: str,
        recipient: str,
        kind: str,
        text: str,
        reply_to: str | None = None,
        sender_node: str | None = None,
        recipient_node: str | None = None,
    ) -> None:
        """Admit a message to the inbox (idempotent by id, A23).

        ``sender_node``/``recipient_node`` name the node each session runs on
        (issue #200); the inbox records them as admission/consumption evidence
        so a cross-node exchange is measurable, not assumed.
        """
        self.inbox.submit(
            Message(
                message_id=message_id,
                sender=sender,
                recipient=recipient,
                task_id=task.id,
                kind=kind,
                payload=text,
                thread_id=reply_to or task.id,
                reply_to=reply_to,
                sender_node=sender_node,
                recipient_node=recipient_node,
            )
        )

    def _append(  # noqa: PLR0913 - one explicit field per event column
        self,
        *,
        task: Task,
        kind: str,
        sender: str,
        recipient: str,
        text: str,
        message_id: str,
        reply_to: str | None = None,
        sender_node: str | None = None,
        recipient_node: str | None = None,
    ) -> Event:
        """Append the message as an event on the task's log (A53).

        Idempotent by message id: a duplicate delivery of the same message
        returns the already-appended event rather than appending a second
        copy (the append-only store refuses the duplicate id anyway; this
        keeps the in-memory store consistent with it, A53).
        """
        existing = self._event_for_message(task.id, message_id)
        if existing is not None:
            return existing
        payload: dict[str, object] = {
            "from_role": sender,
            "to_role": recipient,
            "text": text,
            "message_id": message_id,
            "in_reply_to": reply_to,
        }
        if sender_node is not None:
            payload["sender_node"] = sender_node
        if recipient_node is not None:
            payload["recipient_node"] = recipient_node
        event = Event(
            id=f"ev-{message_id}",
            event_type=f"task.{kind}",
            organization_id=task.organization_id,
            project_id=task.project_id,
            task_id=task.id,
            causation_id=reply_to,
            source=f"channel:{sender}",
            idempotency_key=f"message:{message_id}",
            payload=payload,
        )
        # A handover through the channel is a request on the timeline (A53).
        if event.event_type == "task.handover":
            event.event_type = "task.handover.request"
        self.store.append_event(event)
        return event

    def _event_for_message(self, task_id: str, message_id: str) -> Event | None:
        """The event already appended for a message id, or None."""
        for event in self.store.events_for_task(task_id):
            payload = event.payload if isinstance(event.payload, dict) else {}
            if payload.get("message_id") == message_id:
                return event
        return None

    def _deliver(self, *, event: Event, recipient: str, text: str) -> None:
        """Best-effort delivery of a message to the recipient's session.

        The event is the record; delivery through the sink is a convenience
        for a live session and never fails the channel. A failure is silent
        so the channel stays reliable under a stopped engine.
        """
        if self.sink is None:
            return
        try:
            self.sink.deliver_message(
                message_id=event.id,
                sender=event.source,
                recipient=recipient,
                task_id=event.task_id or "",
                payload=text,
            )
        except Exception:  # noqa: BLE001 - delivery is best-effort; the event is the record
            return

    @staticmethod
    def _checkpoint(task: Task) -> Checkpoint:
        """The task's checkpoint for a handover (ADR-DEV-008)."""
        return Checkpoint(
            id=f"cp-{task.id}",
            attempt_id="",
            task_id=task.id,
            code_reference="",
            test_evidence=[],
            decisions=[],
            next_action="",
        )


__all__ = ["MessageChannel", "MessageEvents", "MessageSink"]
