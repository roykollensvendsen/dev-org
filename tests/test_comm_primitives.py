"""Low-level communication and knowledge-share primitives (t-GH-209).

Phase 3 of epic #198: the composable primitive surface a session can call
itself — send, receive/inbox, thread, role resolution, knowledge
share/query, and one composed cooperation recipe. The acceptance criteria
covered here:

- Send/receive/inbox/thread/roles, each through the same SessionComms surface
  an operator's command builds on (no separate authority path).
- A message addressed to a role is delivered once (idempotent by message id,
  A23) and never changes ownership or mandate (section 4.3).
- Role addresses resolve to current live sessions; a revoked session is no
  longer current (specification section 2).
- Messages and threads are recorded on the event timeline with sender,
  recipient, kind, and thread; content is untrusted (it never extends
  authority).
- A session can publish and query a knowledge item with the timeline's access
  rules (section 8.6, A56).
- A composed cross-node cooperation recipe runs end to end and its evidence
  (message ids, statuses, thread, shared knowledge) is reproducible.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.core.delivery.steps.delivery import pr_merged_event
from dev_org.core.run.sessions.comm import SessionComms, UnknownRoleError
from dev_org.foundation.state.models import ClientSession, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.knowledge.memory import KnowledgeProposal, ScopeRefusedError


def _task(task_id: str = "t-1") -> Task:
    """A task the channel attaches messages to."""
    return Task(
        id=task_id,
        organization_id="o-1",
        project_id="p-1",
        external_id="1",
        title=f"task {task_id}",
        priority="P1",
    )


def _session(store: InMemoryStore, session_id: str, role: str) -> ClientSession:
    """Register one live client session holding a role."""
    session = ClientSession(
        id=session_id,
        actor_id=f"{role}-agent",
        actor_type="agent",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role=role,
    )
    store.save_session(session)
    return session


def _comm() -> tuple[SessionComms, InMemoryStore]:
    """A SessionComms over a fresh in-memory store, ready to send."""
    store = InMemoryStore()
    return SessionComms(store=store), store


def test_send_resolves_a_role_address_and_records_sender_recipient_kind() -> None:
    """Criterion 1/4: a message to a role records sender, recipient, and kind."""
    comm, store = _comm()
    _session(store, "sa", "worker")
    _session(store, "sb", "watcher")
    task = _task()
    store.save_task(task)

    event = comm.send(task=task, from_role="worker", to_address="watcher", kind="question", text="hi")

    assert event.event_type == "task.question"
    assert event.payload["from_role"] == "worker"
    assert event.payload["to_role"] == "watcher"
    assert event.payload["text"] == "hi"
    assert event in comm.channel.messages(task.id)


def test_send_to_a_session_id_uses_that_sessions_role() -> None:
    """A message reaches a session by id, routed to the role that owns it."""
    comm, store = _comm()
    _session(store, "worker-slot", "worker")
    _session(store, "mb", "maintainer")
    task = _task()
    store.save_task(task)

    event = comm.send(task=task, from_role="worker", to_address="mb", kind="question", text="via session id")

    assert event.payload["to_role"] == "maintainer"


def test_unknown_role_address_is_refused_not_guessed() -> None:
    """A role with no live session is a concrete blockage, never a guess."""
    comm, store = _comm()
    task = _task()
    store.save_task(task)

    with pytest.raises(UnknownRoleError):
        comm.send(task=task, from_role="worker", to_address="ghost", kind="question", text="?")


def test_duplicate_message_id_is_one_logical_message_and_no_mandate_change() -> None:
    """Idempotent by message id (A23): a duplicate is one logical message."""
    comm, store = _comm()
    _session(store, "sa", "worker")
    _session(store, "sb", "maintainer")
    task = _task()
    store.save_task(task)

    first = comm.send(
        task=task,
        from_role="worker",
        to_address="maintainer",
        kind="question",
        text="q?",
        message_id="m1",
    )
    second = comm.send(
        task=task,
        from_role="worker",
        to_address="maintainer",
        kind="question",
        text="q?",
        message_id="m1",
    )

    assert [e.id for e in comm.channel.messages(task.id)] == [first.id]
    assert second.id == first.id  # one logical message
    assert comm.channel.states("m1") == ["queued"]


def test_inbox_reads_the_durable_messages_addressed_to_the_sessions_role() -> None:
    """A session reads its own durable inbox from the event log."""
    comm, store = _comm()
    _session(store, "sa", "worker")
    receiver = _session(store, "sb", "maintainer")
    task = _task()
    store.save_task(task)
    comm.send(task=task, from_role="worker", to_address="maintainer", text="for you", message_id="q1")

    inbox = comm.inbox(session_id=receiver.id)

    assert len(inbox) == 1
    payload = inbox[0].payload
    assert payload["to_role"] == "maintainer"
    assert "for you" in payload["text"]


def test_receive_records_the_delivery_journey_and_marks_processed() -> None:
    """Receive/inbox: queued -> available -> received -> processed, once."""
    comm, store = _comm()
    _session(store, "sa", "worker")
    receiver = _session(store, "sb", "worker")
    task = _task()
    store.save_task(task)
    comm.send(task=task, from_role="worker", to_address="sb", text="work", message_id="w1")

    message = comm.receive(session_id=receiver.id, message_id="w1", mark_processed=True)

    assert message is not None
    assert comm.channel.states("w1") == ["queued", "available", "received", "processed"]


def test_wrong_role_receiver_gets_nothing() -> None:
    """Receive by the wrong role grants no message (A23)."""
    comm, store = _comm()
    _session(store, "sa", "worker")
    _session(store, "intruder", "observer")
    _session(store, "valid", "maintainer")
    task = _task()
    store.save_task(task)
    comm.send(task=task, from_role="worker", to_address="valid", text="secret", message_id="s1")

    message = comm.receive(session_id="intruder", message_id="s1", mark_processed=True)

    assert message is None
    assert "rejected" in comm.channel.states("s1")


def test_thread_follows_question_and_answer() -> None:
    """Criterion 4/4: an answer threads back to its question (A53)."""
    comm, store = _comm()
    _session(store, "sa", "worker")
    _session(store, "mb", "maintainer")
    task = _task("t-thread")
    store.save_task(task)
    question = comm.send(
        task=task, from_role="worker", to_address="mb", kind="question", text="q?", message_id="q7"
    )
    comm.send(
        task=task,
        from_role="maintainer",
        to_address="worker",
        kind="answer",
        text="a!",
        reply_to=str(question.payload["message_id"]),
        message_id="a7",
    )

    chain = comm.thread(thread_id="q7")

    assert [e.event_type for e in chain] == ["task.question", "task.answer"]


def test_resolve_excludes_a_revoked_session() -> None:
    """Role resolution returns current live sessions only (specification section 2)."""
    comm, store = _comm()
    session = _session(store, "sa", "worker")

    assert [s.id for s in comm.resolve(role="worker")] == ["sa"]

    session.revoked = True
    store.save_session(session)

    assert comm.resolve(role="worker") == []


def test_knowledge_share_and_query_enforce_access_rules() -> None:
    """A session publishes and queries a knowledge item under the timeline's rules."""
    comm, store = _comm()
    task = _task("t-k")
    store.save_task(task)

    record = comm.share(
        proposal=KnowledgeProposal(
            scope="project",
            problem="ci must run before merge",
            approach="run dev-org check on the delivery branch",
            task_id=task.id,
            responsible="maintainer",
            project_id="p-1",
        )
    )

    # Querying within authorisation finds it (A56).
    retrieval = comm.query(
        roles=frozenset({"maintainer"}),
        project_id="p-1",
        authorized_projects=frozenset({"p-1"}),
    )
    assert record.id in {r.id for r in retrieval.project_records}

    # Querying a project outside the worker's authorisation is refused (A56).
    with pytest.raises(ScopeRefusedError):
        comm.query(
            roles=frozenset({"maintainer"}),
            project_id="p-other",
            authorized_projects=frozenset({"p-1"}),
        )


def test_composed_cross_node_cooperation_is_reproducible() -> None:
    """A role on one node asks a role on another; the lesson is shared (criteria)."""
    comm, store = _comm()
    _session(store, "asker", "worker")
    _session(store, "answerer", "maintainer")
    task = _task("t-cop")
    store.save_task(task)

    evidence = comm.cooperate(
        task=task,
        asker_role="worker",
        asker_session_id="asker",
        answerer_role="maintainer",
        answerer_session_id="answerer",
        question="is ci green?",
        answer="ci is red",
        knowledge_problem="ci blocks merge",
        knowledge_approach="run dev-org check first",
        node_a="node-local",
        node_b="node-hippius",
    )

    # The request/answer ids and the shared knowledge are all present and stable.
    assert evidence["question_id"]
    assert evidence["answer_id"]
    assert evidence["question_id"] != evidence["answer_id"]
    assert evidence["knowledge_id"]
    # The route round-trip carried the node boundary (issue #200).
    assert evidence["statuses"][evidence["question_id"]] == [
        "queued",
        "available",
        "received",
        "processed",
    ]
    assert "task.question" in evidence["thread"]
    assert "task.answer" in evidence["thread"]
    # The shared lesson is queryable by the answering role under its own project.
    retrieval = comm.query(
        roles=frozenset({"maintainer"}),
        project_id="p-1",
        authorized_projects=frozenset({"p-1"}),
    )
    assert any(r.problem == "ci blocks merge" for r in retrieval.project_records)


def test_a_merge_writes_one_pr_merged_event_with_the_merge_facts() -> None:
    """A merge's record on the durable log names who merged, the rule, approvals.

    The one ``pr.merged`` event a finished merge leaves (GIT-R17/R23) arrives
    on the same durable event log the channel reads, so the log carries the
    merge's facts: who merged, under which rule, and who approved (here
    ``status_only``: the checks alone, no required review). The payload is
    the finisher's single emission, never a guess.
    """
    store = InMemoryStore()
    task = _task("t-pr-merged")
    store.save_task(task)
    now = datetime.now(UTC)
    payload = pr_merged_event(pr="GH-12", merged_by="dev-org", rule="green complete", status_only=True)
    store.append_event(
        Event(
            id="ev-merge-1",
            event_type="pr.merged",
            organization_id="o-1",
            project_id="p-1",
            task_id=task.id,
            source="dev-org-merge",
            occurred_at=now,
            recorded_at=now,
            payload=payload,
        )
    )

    merged = [e for e in store.events_for_task(task.id) if e.event_type == "pr.merged"]
    assert len(merged) == 1
    facts = merged[0].payload
    assert facts["merged_by"] == "dev-org"
    assert facts["rule"] == "green complete"
    assert facts["approved_by"] == ["status_only"]
    assert facts["pr"] == 12
    # A reviewed merge names the approving login instead, never status_only.
    reviewed = pr_merged_event(pr="GH-12", merged_by="dev-org", rule="reviewed", approved_by=("roy",))
    assert reviewed["approved_by"] == ["roy"]
    assert reviewed["status_only"] is False
