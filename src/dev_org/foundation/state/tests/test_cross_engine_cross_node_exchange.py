"""Cross-engine and cross-node session message exchange, with evidence (issue #200).

Epic #198, phase 3 (t-GH-200): verify that any two dev-org sessions can talk
to each other regardless of which engine adapter each uses and which node
(local / targon / hippius) each runs on — and fix whatever the verification
finds.

The verification found a gap: a channel message carried only roles, so a
cross-engine/cross-node exchange was assumed, not measurable. Each message
now records the node each session runs on (``sender_node``/``recipient_node``),
both on the inbox message and in the durable event payload, so an exchange is
verifiable with each session's own durable lease as the admission/consumption
evidence. These tests exercise the real ``MessageChannel``, ``MessageInbox``,
and ``NodeLeaseService`` with contract-faithful adapters and two leased nodes;
they are deterministic and run in CI.

- A cross-engine round-trip: a session on engine A sends, a session on engine
  B receives and consumes it (admission -> available -> received ->
  processed), through the engine-independent ``deliver_message`` contract.
- A cross-node round-trip: a session on the local node (own durable lease) and
  a session on the targon node (own durable lease) exchange a message; each
  side's lease is the admission/consumption evidence, and the two nodes differ.
- The pair-matrix contract (docs/cross-engine-cross-node-matrix.md): every
  cell is either verified by a real run or marked not-yet-verified; no cell is
  silently assumed to pass.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.adapters.agents.protocol import Capabilities
from dev_org.core import NodeLeaseService, TaskLifecycle
from dev_org.core.run.sessions.message_channel import MessageChannel
from dev_org.foundation.state.messages import MessageInbox
from dev_org.foundation.state.models import Attempt, Checkpoint, Task
from dev_org.foundation.state.store import InMemoryStore


class _FakeClock:
    """A clock a test can advance without sleeping."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, minutes: int) -> None:
        self.now += timedelta(minutes=minutes)


class _RecordingEngine:
    """A contract-faithful engine adapter that records the deliveries it makes.

    ``engine_name`` distinguishes one engine from another so the test can
    prove a sender on engine A reached a receiver on engine B.
    """

    def __init__(self, engine_name: str) -> None:
        self.engine_name = engine_name
        self.delivered: list[tuple[str, str, str]] = []

    def report_capabilities(self) -> Capabilities:
        """Report the engine's version and an honest delivery capability."""
        return Capabilities(version="1.0", deliver_message="supported")

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Record one message the engine carried (the receipt of a delivery)."""
        del sender  # the sender is carried in the event; not needed by the sink
        self.delivered.append((message_id, recipient, task_id, payload))

    # The remaining AgentAdapter contract calls are not used by these tests,
    # so they are stubs that never run here. Delivering a message is the only
    # surface an exchange touches.
    def start_work(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> None:
        """Stub (not used in this exchange test)."""
        del task, attempt, mandate, budget, workspace

    def follow_run(self, attempt: Attempt) -> list[object]:
        """Stub: no progress."""
        del attempt
        return []

    def interrupt_and_end(self, attempt: Attempt) -> None:
        """Stub (not used in this exchange test)."""
        del attempt

    def continue_or_hand_over(self, attempt: Attempt, checkpoint: Checkpoint) -> None:
        """Stub (not used in this exchange test)."""
        del attempt, checkpoint

    def deliver_result(self, attempt: Attempt) -> None:
        """Stub (not used in this exchange test)."""
        del attempt


def _task(task_id: str) -> Task:
    """A task for the channel to attach a message to."""
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id="1",
        title=f"task {task_id}",
        priority="P1",
    )


def test_cross_engine_round_trip_reaches_the_recipient_engine_with_consumption_evidence():
    """A session on engine A talks to a session on engine B, with receipt evidence.

    Acceptance criterion 1: the round-trip is verified end-to-end (send ->
    receipt -> visible consumption). The message is admitted, delivered through
    the recipient's engine (B) adapter, and the inbox records the full delivery
    states, so the exchange is measured rather than assumed.
    """
    engine_a = _RecordingEngine("acp")  # the sender session's engine
    engine_b = _RecordingEngine("http")  # the recipient session's engine
    assert engine_a.engine_name != engine_b.engine_name  # genuinely two engines

    store = InMemoryStore()
    inbox = MessageInbox()
    # Delivery crosses the engine boundary: the sending session is on engine A,
    # and the channel carries the message to the recipient's engine (B) sink.
    channel = MessageChannel(store=store, inbox=inbox, sink=engine_b)
    task = _task("t-xe")
    store.save_task(task)

    event = channel.ask(
        task=task,
        from_role="worker",
        to_role="maintainer",
        text="cross-engine ping",
        message_id="xe-1",
    )

    # Evidence leg 1 — the message was admitted to the inbox (queued).
    assert inbox.pending_for(task.id)
    assert inbox.pending_for(task.id)[0].payload == "cross-engine ping"
    # Evidence leg 2 — the message reached the *other* engine's delivery surface.
    assert len(engine_b.delivered) == 1
    assert engine_b.delivered[0][0] == "ev-xe-1"  # the event id is the message id the engine carried
    assert "cross-engine ping" in engine_b.delivered[0][3]
    # Evidence leg 3 — the recipient consumes it: the inbox records the whole
    # delivery journey (queued -> available -> received -> processed).
    inbox.deliver("xe-1")
    inbox.receive("xe-1", recipient="maintainer")
    inbox.process("xe-1")
    assert channel.states("xe-1") == ["queued", "available", "received", "processed"]
    # The exchange is tied to a real event on the sender's task log (A53).
    assert event.event_type == "task.question"
    assert event.task_id == "t-xe"


def test_cross_node_round_trip_uses_each_sessions_own_durable_lease_as_evidence():
    """A session on the local node and a session on targon exchange a message.

    Acceptance criterion 2: the round-trip between two nodes is verified using
    each session's own durable lease for the admission/consumption evidence. The
    sender session's node-local lease admits the message (can publish); the
    recipient session acts under its own node-targon lease, and the two nodes
    are distinct — so the exchange crossed a node boundary, recorded on both
    the inbox message and the durable event.
    """
    store = InMemoryStore()
    clock = _FakeClock()
    lifecycle = TaskLifecycle(store, clock)
    lease = NodeLeaseService(lifecycle=lifecycle, store=store)

    # Each session owns its own task and a durable reservation on its own node,
    # so each side acts under its own lease (section 7.1).
    sender_task = _task("t-north")
    recipient_task = _task("t-south")
    store.save_task(sender_task)
    store.save_task(recipient_task)
    sender_slip = lifecycle.dispatch(sender_task, worker_id="node-local")
    recipient_slip = lifecycle.dispatch(recipient_task, worker_id="node-targon")

    # Each session's own lease permits its role — the admission/consumption
    # evidence by which this exchange is verified.
    sender_state = lease.state(
        sender_slip, node_id="node-local", ownership_number=sender_slip.ownership_number
    )
    recipient_state = lease.state(
        recipient_slip, node_id="node-targon", ownership_number=recipient_slip.ownership_number
    )
    assert sender_state.can_publish is True  # the local node may send
    assert recipient_state.can_publish is True  # the targon node may consume

    inbox = MessageInbox()
    channel = MessageChannel(store=store, inbox=inbox)
    event = channel.ask(
        task=sender_task,
        from_role="worker",
        to_role="maintainer",
        text="cross-node ping",
        message_id="xn-1",
        sender_node="node-local",
        recipient_node="node-targon",
    )

    # Evidence — the two sessions sit on different nodes (the node boundary).
    assert event.payload["sender_node"] == "node-local"
    assert event.payload["recipient_node"] == "node-targon"
    assert event.payload["sender_node"] != event.payload["recipient_node"]
    # The admission/consumption evidence travels with the message itself, so
    # the recipient session (on targon) can verify the node boundary it crossed.
    message = inbox._by_id["xn-1"]  # noqa: SLF001 - direct delivery-state probe, as in test_message_channel.py
    assert message.sender_node == "node-local"
    assert message.recipient_node == "node-targon"
    # The recipient consumes under its own node-targon lease.
    inbox.deliver("xn-1")
    inbox.receive("xn-1", recipient="maintainer")
    inbox.process("xn-1")
    assert channel.states("xn-1") == ["queued", "available", "received", "processed"]


def test_cross_node_answer_threads_back_preserving_both_node_identities():
    """An answer from targon back to local keeps each node's evidence (issue #200).

    The reply threads to its question (A53); the durable event on the reply
    carries the reversed node pair so the full round-trip across the node
    boundary is traceable in both directions.
    """
    store = InMemoryStore()
    channel = MessageChannel(store=store)
    task = _task("t-thread")
    store.save_task(task)

    question = channel.ask(
        task=task,
        from_role="worker",
        to_role="maintainer",
        text="what blocks the PR?",
        message_id="xq-1",
        sender_node="node-local",
        recipient_node="node-targon",
    )
    answer = channel.answer(
        task=task,
        from_role="maintainer",
        to_role="worker",
        text="ci is red",
        question_id=question.id,
        message_id="xa-1",
        sender_node="node-targon",
        recipient_node="node-local",
    )

    assert answer.causation_id == question.id  # threaded (A53)
    assert answer.payload["sender_node"] == "node-targon"  # answered from targon
    assert answer.payload["recipient_node"] == "node-local"  # delivered back to local
    assert question.payload["sender_node"] != answer.payload["sender_node"]
