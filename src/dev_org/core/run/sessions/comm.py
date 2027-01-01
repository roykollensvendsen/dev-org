"""Low-level session-to-session communication and knowledge-share primitives.

Phase 3 of epic #198 (t-GH-209): expose the organisation's communication as a
composable, low-level primitive surface that a session can call itself, in
addition to the operator-facing commands. The durable message channel
(section 4.3, #99) and the experience memory (section 8.6, t-GH-100) already
exist; this service is the *primitive* over them — send, receive/inbox,
thread, role resolution, knowledge share/query, and one composed cooperation
recipe — so a higher-level flow (an agent with a role delegating to another
role, asking, answering, handing over, sharing a fact) is built from small,
verifiable steps.

Design — same surface for operator and session, no separate authority path:

- ``send`` delivers a message to a session identified by a role address or a
  concrete session id. A role address resolves, through ``resolve``, to its
  current live sessions (specification section 2 unambiguity rules) and a
  message to a role is delivered once (idempotent by message id, A23); it
  never changes ownership, reservation, or mandate (section 4.3).
- ``inbox`` reads the session's own durable inbox: the channel events on the
  event log addressed to that session's role. ``receive`` records the
  delivery journey (queued -> available -> received -> processed) in the
  inbox journal and, with ``mark_processed``, processes the message; waiting
  blocks only the task that actually depends on the message.
- ``thread`` lists an inspectable question/answer/handover conversation by
  following the ``causation_id``/``in_reply_to`` chain.
- ``knowledge: share``/``query`` publish and recall a durable fact or finding
  tied to org/project/task, through the existing experience memory, with the
  timeline's access rules.
- ``cooperate`` composes one small recipe end to end — role A asks role B on
  another node, B answers, and a lesson is shared — and returns the evidence
  (message ids, statuses, thread, shared knowledge) so the cooperation is
  reproducible.

Placement is the core (ADR-DEV-011/012): this service composes other core
services and depends only on the ``CommsRecords`` contract; it never names an
engine, a gateway, or a transport. Choosing how a message is carried to a
running session (the engine sink) or which node/transport reaches the durable
channel is the caller's job.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.run.sessions.message_channel import MessageChannel, MessageEvents
from dev_org.foundation.state.messages import Message, MessageInbox
from dev_org.foundation.support.knowledge.memory import (
    KnowledgeMemory,
    KnowledgeProposal,
    KnowledgeRecords,
    KnowledgeRetrieval,
)

if TYPE_CHECKING:
    from dev_org.foundation.state.models import ClientSession, Event, KnowledgeRecord, Task

#: The channel event types that carry a worker-to-worker message (A53).
_MESSAGE_EVENT_TYPES = frozenset({"task.question", "task.answer", "task.handover.request"})


class CommsRecords(MessageEvents, KnowledgeRecords, Protocol):
    """The events, sessions and knowledge records the primitives use.

    It combines what the channel and the memory ask for, because this service
    hands its store on to both, and adds the reads it makes itself.
    """

    def all_events(self) -> list[Event]:
        """Every event in the log, oldest first."""
        ...

    def get_session(self, session_id: str) -> ClientSession | None:
        """The stored client session, or None."""
        ...

    def sessions_for_role(self, role: str) -> list[ClientSession]:
        """Every live (not revoked) session registered for a role."""
        ...


class UnknownRoleError(Exception):
    """A message addressed to a role that currently resolves to no live session."""


def _message_events(events: list[Event]) -> list[Event]:
    """The events that carry a message, in the order of the log."""
    return [event for event in events if event.event_type in _MESSAGE_EVENT_TYPES]


def _payload(event: Event) -> dict[str, Any]:
    """The message an event carries, empty when it is not readable."""
    return event.payload if isinstance(event.payload, dict) else {}


def _own_ids(event: Event) -> tuple[Any, Any]:
    """The two ids a message is known by: its event id and its message id."""
    return event.id, _payload(event).get("message_id")


def _belongs(event: Event, seed_ids: set[str]) -> bool:
    """Whether a message is one of the seeds, or answers or follows from one."""
    named = (*_own_ids(event), event.causation_id, _payload(event).get("in_reply_to"))
    return any(name in seed_ids for name in named)


class SessionComms:
    """Low-level communication and knowledge primitives over the durable store.

    ``store`` is the authoritative durable store carrying the event log and the
    session rows. ``channel`` composes the event log with an inbox journal and
    (optionally) an engine sink supplied by the caller; ``registry``-independent
    role resolution reads straight from the store, and ``memory`` is the
    experience-memory service (section 8.6).
    """

    def __init__(
        self,
        *,
        store: CommsRecords,
        channel: MessageChannel | None = None,
        memory: KnowledgeMemory | None = None,
    ) -> None:
        """Bind the primitives to the durable store and its services."""
        self.store = store
        self.channel = channel or MessageChannel(store=store, inbox=MessageInbox())
        self.memory = memory or KnowledgeMemory(store=store)

    # -- roles: resolve a role address to its current live sessions -------------

    def resolve(self, *, role: str) -> list[ClientSession]:
        """The current live sessions holding a role (specification section 2).

        Returns the non-revoked client sessions registered for the role, in
        creation order. A role that currently has no live session resolves to
        an empty list, so the caller can report that a role address is not
        reachable rather than guessing a worker.
        """
        return self.store.sessions_for_role(role)

    def resolve_recipient(self, to_address: str) -> str:
        """The recipient role of a ``to`` address: a session id or a role.

        When ``to_address`` is a registered live session id, its role is the
        recipient; otherwise the address is treated as a role, which must
        resolve to at least one live session. This lets a message reach a role
        even when the worker holding it changes (section 2).
        """
        session = self.store.get_session(to_address)
        if session is not None and not session.revoked:
            return session.role
        if not self.resolve(role=to_address):
            msg = f"role {to_address} currently resolves to no live session"
            raise UnknownRoleError(msg)
        return to_address

    # -- send ------------------------------------------------------------------

    def send(  # noqa: PLR0913 - every parameter is an explicit, caller-chosen input to a message
        self,
        *,
        task: Task,
        from_role: str,
        to_address: str,
        kind: str = "question",
        text: str,
        reply_to: str | None = None,
        message_id: str | None = None,
        sender_node: str | None = None,
        recipient_node: str | None = None,
    ) -> Event:
        """Deliver a message to a session or role; return the durable event.

        ``to_address`` is resolved to its recipient role. ``kind`` is
        ``question`` (thread start) or ``answer`` (takes ``reply_to``); an
        answer threads back to its question (A53). A duplicate ``message_id``
        is one logical message (A23) and never changes ownership or mandate.
        The event is the record; delivery to a running session is the caller's
        supplied sink and never fails the channel.
        """
        recipient_role = self.resolve_recipient(to_address)
        if kind == "answer":
            if reply_to is None:
                msg = "an answer needs --reply-to, the question's message id"
                raise ValueError(msg)
            return self.channel.answer(
                task=task,
                from_role=from_role,
                to_role=recipient_role,
                text=text,
                question_id=reply_to,
                message_id=message_id,
                sender_node=sender_node,
                recipient_node=recipient_node,
            )
        if kind != "question":
            msg = f"unknown message kind {kind!r}; use question or answer"
            raise ValueError(msg)
        return self.channel.ask(
            task=task,
            from_role=from_role,
            to_role=recipient_role,
            text=text,
            message_id=message_id,
            sender_node=sender_node,
            recipient_node=recipient_node,
        )

    # -- receive / inbox --------------------------------------------------------

    def inbox(self, *, session_id: str) -> list[Event]:
        """The session's own durable inbox, oldest first.

        Reads the channel events addressed to the session's role from the
        event log — the durable record, independent of which process admitted
        the message. ``None`` is never returned here: an unknown session id
        has an empty (not guessed) inbox.
        """
        session = self.store.get_session(session_id)
        role = session.role if session is not None else ""
        messages = _message_events(self.store.all_events())
        return [event for event in messages if _payload(event).get("to_role") == role]

    def receive(self, *, session_id: str, message_id: str, mark_processed: bool = False) -> Message | None:
        """A session reads a message and, on request, marks it processed.

        Records the delivery journey (available -> received, and processed
        with ``mark_processed``) in the inbox journal against the session's
        role; a duplicate or already-processed delivery is one logical message
        (A23), and a message for the wrong role grants nothing. Returns the
        message when read, ``None`` when it was already handled or rejected.
        """
        session = self.store.get_session(session_id)
        if session is None:
            return None
        # The channel marks the message available, then the session reads it.
        # ``receive`` is idempotent by message id (A23): reading a message
        # already received or processed is one logical processing, and an
        # already-processed message is returned so a re-read is not a second
        # mandate (section 4.3). A message for the wrong role, an unknown id,
        # or an expired message returns None.
        self.channel.inbox.deliver(message_id)
        received = self.channel.inbox.receive(message_id, recipient=session.role)
        if received is None:
            return None
        if mark_processed:
            self.channel.inbox.process(message_id)
        return received

    # -- thread -----------------------------------------------------------------

    def thread(self, *, thread_id: str) -> list[Event]:
        """The inspectable conversation rooted at a message id, in order.

        A question event and every message whose ``causation_id`` (or
        ``in_reply_to``) resolves back to that question form the thread. The
        seed may be either the question's event id or its message id; empty
        when no message matches so the caller can report honestly.
        """
        messages = _message_events(self.store.all_events())
        seed_ids = {
            str(_payload(event).get("message_id") or event.id)
            for event in messages
            if thread_id in _own_ids(event)
        }
        # Order oldest first: the event's own time (the message happened then),
        # with the stable id as a tiebreak so the view is deterministic when
        # several messages share a timestamp.
        return sorted(
            (event for event in messages if _belongs(event, seed_ids)),
            key=lambda e: ((e.occurred_at or e.recorded_at), e.id),
        )

    # -- knowledge share / query --------------------------------------------------

    def share(self, *, proposal: KnowledgeProposal) -> KnowledgeRecord:
        """Publish a durable fact or finding (section 8.6)."""
        return self.memory.propose(proposal)

    def query(
        self,
        *,
        roles: frozenset[str],
        project_id: str | None = None,
        authorized_projects: frozenset[str] = frozenset(),
    ) -> KnowledgeRetrieval:
        """Recall scoped knowledge with the timeline's access rules (A56)."""
        return self.memory.retrieve(
            roles=roles,
            project_id=project_id,
            authorized_projects=authorized_projects,
        )

    # -- compose: cooperate -------------------------------------------------------

    def cooperate(  # noqa: PLR0913 - one explicit input per field of the recipe
        self,
        *,
        task: Task,
        asker_role: str,
        asker_session_id: str,
        answerer_role: str,
        answerer_session_id: str,
        question: str,
        answer: str,
        knowledge_problem: str,
        knowledge_approach: str,
        node_a: str = "node-local",
        node_b: str = "node-local",
    ) -> dict[str, object]:
        """One composed cooperation, end to end, and its reproducible evidence.

        The recipe: role A (on a session) asks role B (on another session and
        node), B reads and answers, and the lesson is shared into the
        experience memory. The returned evidence — message ids, delivery
        statuses, the thread, and the shared knowledge id — lets an operator
        reproduce and verify the whole cooperation instead of trusting it.
        """
        question_id = f"msg-{asker_role}-{task.id}-q"
        answer_id = f"msg-{answerer_role}-{task.id}-a"
        asked = self.send(
            task=task,
            from_role=asker_role,
            to_address=answerer_session_id,
            kind="question",
            text=question,
            message_id=question_id,
            sender_node=node_a,
            recipient_node=node_b,
        )
        self.receive(session_id=answerer_session_id, message_id=question_id, mark_processed=True)
        self.send(
            task=task,
            from_role=answerer_role,
            to_address=asker_session_id,
            kind="answer",
            text=answer,
            reply_to=question_id,
            message_id=answer_id,
            sender_node=node_b,
            recipient_node=node_a,
        )
        record = self.share(
            proposal=KnowledgeProposal(
                scope="project",
                problem=knowledge_problem,
                approach=knowledge_approach,
                task_id=task.id,
                responsible=answerer_role,
                project_id=task.project_id,
            )
        )
        return {
            "question_id": question_id,
            "answer_id": answer_id,
            "question_event_id": asked.id,
            "statuses": {
                question_id: self.channel.states(question_id),
                answer_id: self.channel.states(answer_id),
            },
            "thread": [e.event_type for e in self.thread(thread_id=question_id)],
            "knowledge_id": record.id,
        }


__all__ = ["SessionComms", "UnknownRoleError"]
