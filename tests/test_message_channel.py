"""MessageChannel: worker-to-worker questions, answers, handover (issue #99).

A53: two workers with different roles send questions, answers, and a
handover through the organization's channel, tied to the task's event log;
a duplicate is processed once; messages appear on the task's timeline and
do not change ownership or mandate. The channel composes the existing
MessageInbox (idempotency + delivery state, A23) with the task's event log
and the engine's deliver_message contract.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.agents.protocol import Capabilities
from dev_org.core.handover import HandoverService
from dev_org.core.lifecycle import TaskLifecycle
from dev_org.core.message_channel import MessageChannel
from dev_org.gateway.service import GatewayService
from dev_org.policy.engine import CREATE_PR, PolicyEngine, Rule
from dev_org.state.messages import MessageInbox
from dev_org.state.models import Attempt, Checkpoint, Task
from dev_org.state.store import InMemoryStore


def _task(task_id: str = "t-1") -> Task:
    """A task for the channel to attach messages to."""
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id="GH-1",
        title=f"task {task_id}",
        priority="P1",
    )


_DOWN = "engine is down"


class FakeSink:
    """A delivery sink that records every deliver_message call."""

    def __init__(self) -> None:
        """Start with no deliveries."""
        self.delivered: list[tuple[str, str, str]] = []

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Record one delivery."""
        del message_id, sender, task_id
        self.delivered.append((recipient, payload))


class FakeEngine:
    """A contract-faithful engine for the handover path."""

    engine_name = "fake"

    def report_capabilities(self) -> Capabilities:
        """The engine's capabilities."""
        return Capabilities(version="1.0")

    def start_work(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> None:
        """Start work (never used in these tests)."""
        del task, attempt, mandate, budget, workspace

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Deliver a message (never used in these tests)."""
        del message_id, sender, recipient, task_id, payload

    def follow_run(self, attempt: Attempt) -> list[object]:
        """No follow-run events."""
        del attempt
        return []

    def interrupt_and_end(self, attempt: Attempt) -> None:
        """Nothing to interrupt."""
        del attempt

    def continue_or_hand_over(self, attempt: Attempt, checkpoint: Checkpoint) -> None:
        """Record that a handover continued to this attempt."""
        del checkpoint
        self.continued_to = attempt.id  # type: ignore[attr-defined]

    def deliver_result(self, attempt: Attempt) -> None:
        """Nothing to deliver."""
        del attempt


def _handover_rig() -> tuple[HandoverService, TaskLifecycle, InMemoryStore, FakeEngine, Task]:
    """A handover service wired to a lifecycle and a fake engine."""
    store = InMemoryStore()
    lifecycle = TaskLifecycle(store, lambda: datetime(2026, 11, 27, 9, 0, tzinfo=UTC))
    task = _task()
    store.save_task(task)
    lifecycle.dispatch(task)
    lifecycle.wait(task, wait_condition="ci:sha:checks", next_action="merge the PR")
    policy = PolicyEngine(
        version="1.0",
        rules=[
            Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason="opening a PR is in the mandate")
        ],
    )
    git = _FakeGit()
    gateway = GatewayService(board=_FakeBoard(), git=git, policy=policy, ownership=lambda: True)
    service = HandoverService(lifecycle=lifecycle, gateway=gateway, store=store)
    return service, lifecycle, store, FakeEngine(), task


class _FakeBoard:
    """A board double for the handover path."""

    def open_pr(self, **kwargs: object) -> int:
        """A PR number for any open_pr call."""
        del kwargs
        return 1

    def current_user(self) -> str:
        """A stable user name."""
        return "test"


class _FakeGit:
    """A git double for the handover path."""

    def branch(self, task_id: str) -> str:
        """A stable branch per task."""
        return f"devorg-{task_id}-fix"

    def push(self, branch: str) -> None:
        """Pushing always succeeds."""
        del branch


def test_a_question_lands_on_the_task_event_log() -> None:
    """A53: the question appears on the task's timeline."""
    store = InMemoryStore()
    channel = MessageChannel(store=store)

    event = channel.ask(task=_task(), from_role="worker", to_role="maintainer", text="how do I fix this?")

    assert event.event_type == "task.question"
    assert event.task_id == "t-1"
    assert event.payload["from_role"] == "worker"
    assert event.payload["to_role"] == "maintainer"
    assert event.payload["text"] == "how do I fix this?"
    assert [e.event_type for e in channel.messages("t-1")] == ["task.question"]


def test_an_answer_threads_back_to_its_question() -> None:
    """A53: the answer's causation_id points at the question (the thread)."""
    store = InMemoryStore()
    channel = MessageChannel(store=store)
    question = channel.ask(task=_task(), from_role="worker", to_role="maintainer", text="q?")

    answer = channel.answer(
        task=_task(), from_role="maintainer", to_role="worker", text="a!", question_id=question.id
    )

    assert answer.event_type == "task.answer"
    assert answer.causation_id == question.id  # threaded to the question
    assert answer.payload["in_reply_to"] == question.id
    assert [e.event_type for e in channel.messages("t-1")] == ["task.question", "task.answer"]


def test_a_duplicate_question_is_one_logical_message() -> None:
    """A53: delivering the same message twice gives one logical processing."""
    store = InMemoryStore()
    inbox = MessageInbox()
    channel = MessageChannel(store=store, inbox=inbox)

    first = channel.ask(task=_task(), from_role="worker", to_role="maintainer", text="q?", message_id="msg-1")
    # The same message id delivered again: one event on the log, and the
    # inbox keeps it as one message (A23).
    second = channel.ask(
        task=_task(), from_role="worker", to_role="maintainer", text="q?", message_id="msg-1"
    )

    assert [e.id for e in channel.messages("t-1")] == [first.id]
    assert second.id == first.id  # the same event, not a copy
    assert channel.states("msg-1") == ["queued"]


def test_messages_are_delivered_through_the_sink() -> None:
    """A message reaches the recipient's session via the engine contract."""
    store = InMemoryStore()
    sink = FakeSink()
    channel = MessageChannel(store=store, sink=sink)

    channel.ask(task=_task(), from_role="worker", to_role="maintainer", text="help")

    assert len(sink.delivered) == 1
    recipient, payload = sink.delivered[0]
    assert recipient == "maintainer"
    assert "help" in payload


def test_a_delivery_failure_never_fails_the_channel() -> None:
    """The event is the record; a stopped engine does not lose the message."""
    store = InMemoryStore()

    class BrokenSink:
        def deliver_message(
            self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
        ) -> None:
            del message_id, sender, recipient, task_id, payload
            raise RuntimeError(_DOWN)

    channel = MessageChannel(store=store, sink=BrokenSink())

    event = channel.ask(task=_task(), from_role="worker", to_role="maintainer", text="still recorded")

    assert event.task_id == "t-1"  # the message is on the log despite the failure


def test_a_handover_through_the_channel_continues_to_the_next_worker() -> None:
    """A53: a handover through the channel is the basis for the continuation."""
    service, _, store, engine, task = _handover_rig()
    channel = MessageChannel(store=store, handover=service)
    checkpoint = Checkpoint(
        id="cp-1",
        attempt_id="a-1",
        task_id=task.id,
        code_reference="branch/commit",
        test_evidence=["checks green"],
        decisions=["reuse the PR"],
        wait_conditions=["ci:sha:checks"],
        next_action="merge the PR",
    )

    attempt_id = channel.hand_over(
        task=task,
        from_role="worker",
        to_role="maintainer",
        text="please take this over",
        engine=engine,
        engine_name="fake",
        checkpoint=checkpoint,
    )

    assert attempt_id  # the handover continued to a new attempt
    assert [e.event_type for e in channel.messages(task.id)] == ["task.handover.request"]
    request = channel.messages(task.id)[0]
    assert request.payload["from_role"] == "worker"
    assert request.payload["to_role"] == "maintainer"
    # The continuation is the basis for the next worker.
    assert getattr(engine, "continued_to", "") == attempt_id


def test_wrong_recipient_gets_no_message() -> None:
    """A23: a message for the wrong recipient grants nothing."""
    store = InMemoryStore()
    inbox = MessageInbox()
    channel = MessageChannel(store=store, inbox=inbox)

    channel.ask(task=_task(), from_role="worker", to_role="maintainer", text="secret", message_id="msg-2")

    # The inbox refuses a receive by the wrong role.
    received = inbox.receive("msg-2", recipient="worker")
    assert received is None
    assert "rejected" in channel.states("msg-2")
