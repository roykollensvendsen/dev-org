"""The ``answer`` command: reply to a question that waits on the operator.

``dev-org answer <issue> "<your answer>"`` is the command the ``status``
NEEDS YOU view suggests for a ``needs:human``/``needs:decision`` question. It
must work as printed (CLI-R12, t-GH-610): it resolves the issue's task from
the durable log, threads the operator's reply back to the newest unanswered
``task.question`` on that task's thread, records a ``task.answer`` on the
issue's timeline, and delivers it to the worker's running session through the
channel's sink (A53, ADR-DEV-012). The document test that runs every
suggested command would break the build if this command ever drifted from the
message channel, so the suggestion stays honest.
"""

from __future__ import annotations

import ast
import inspect
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import get_protocol_members

import pytest

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.core.run.sessions.message_channel import MessageEvents
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import answer as answer_command
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.message import message_wiring
from dev_org.foundation.state.models import Event, Task
from dev_org.foundation.state.store import InMemoryStore, TaskStore

NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()


class _Sink:
    """A delivery sink double that records every delivery."""

    def __init__(self) -> None:
        """No deliveries yet."""
        self.delivered: list[tuple[str, str, str]] = []

    def deliver_message(
        self, message_id: str, sender: str, recipient: str, task_id: str, payload: str
    ) -> None:
        """Record one delivery."""
        del sender, task_id
        self.delivered.append((recipient, payload, message_id))


def _task(external_id: str) -> Task:
    """A task for one issue number."""
    return Task(
        id=f"t-{external_id}",
        organization_id="o-1",
        project_id="p-1",
        external_id=external_id,
        title=f"issue {external_id}",
    )


def _question(store: InMemoryStore, task: Task, *, text: str, mid: str = "msg-q1") -> Event:
    """A worker's question on the task, as the channel would record it."""
    event = Event(
        id=f"ev-{mid}",
        event_type="task.question",
        organization_id=task.organization_id,
        project_id=task.project_id,
        task_id=task.id,
        source="channel:worker",
        occurred_at=NOW,
        recorded_at=NOW,
        payload={
            "from_role": "worker",
            "to_role": "operator",
            "text": text,
            "message_id": mid,
            "in_reply_to": None,
        },
    )
    store.append_event(event)
    return event


def _patch_log(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryStore | SimpleNamespace, sink: _Sink | None = None
) -> None:
    """Wire the answer command to a given log and delivery sink."""
    monkeypatch.setattr(durable_store, "open_store", lambda: store)
    delivery = (lambda: sink) if sink is not None else _Sink
    monkeypatch.setattr(message_wiring, "delivery_sink", delivery)
    monkeypatch.setattr(status_module, "issue_now", lambda _n: status_module.IssueNow(lines=[], needs_you=0))


@pytest.fixture(autouse=True)
def fix_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """A fixed moment for the ``at <time>`` line."""
    from dev_org.entries.commands import answer as answer_module  # noqa: PLC0415 - a seam to the module under test

    monkeypatch.setattr(answer_module, "_now", lambda: NOW)


@pytest.fixture(autouse=True)
def as_the_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    """Play the operator: a check run inside a delivery inherits its mark, which refuses ``answer``."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)


def _store_with_question(external_id: str = "15") -> tuple[InMemoryStore, Task]:
    """An in-memory log holding one open question for an issue."""
    store = InMemoryStore()
    task = _task(external_id)
    store.save_task(task)
    _question(store, task, text="which payment provider?")
    return store, task


def test_answer_records_on_the_timeline_and_delivers_to_the_sink(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A53: answering records a ``task.answer`` and reaches the worker's session."""
    store, task = _store_with_question()
    sink = _Sink()
    _patch_log(monkeypatch, store, sink)

    assert cli.main(["answer", "15", "Use the card provider's own invoice product."]) == 0

    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("answered #15 at ")
    assert "your answer:" in out
    assert "Use the card provider's own invoice product." in out
    assert "0 need you now" in out
    # the answer landed on the issue's timeline as a task.answer event
    kinds = [e.event_type for e in store.events_for_task(task.id)]
    assert kinds[-1] == "task.answer"
    answer = store.events_for_task(task.id)[-1]
    assert answer.causation_id == "msg-q1"  # threaded back to the question
    assert answer.payload["from_role"] == "operator"
    assert answer.payload["to_role"] == "worker"
    # and the worker's session was reached through the sink
    assert sink.delivered
    recipient, payload, _mid = sink.delivered[0]
    assert recipient == "worker"
    assert "Use the card provider's own invoice product." in payload


def test_answer_asks_only_for_tasks_and_message_events() -> None:
    """The command never names the whole store; its contract is the two small ones (issue #2983)."""
    nodes = list(ast.walk(ast.parse(inspect.getsource(answer_command))))
    imported = {alias.name for node in nodes if isinstance(node, ast.ImportFrom) for alias in node.names}
    named = {getattr(node, "id", None) or getattr(node, "attr", None) for node in nodes}
    assert "TaskStore" in imported & named
    assert "Store" not in imported | named

    asked_for = get_protocol_members(answer_command.AnswerRecords)
    assert asked_for == get_protocol_members(TaskStore) | get_protocol_members(MessageEvents)


def test_a_question_is_answered_through_only_tasks_and_message_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A store offering only those operations is enough to put the answer on the timeline."""
    full, task = _store_with_question()
    operations = get_protocol_members(TaskStore) | get_protocol_members(MessageEvents)
    narrow = SimpleNamespace(**{name: getattr(full, name) for name in operations})
    assert not hasattr(narrow, "attempts_for_task")
    assert not hasattr(narrow, "all_events")
    _patch_log(monkeypatch, narrow)

    assert cli.main(["answer", "15", "the card provider"]) == 0

    answered = full.events_for_task(task.id)[-1]
    assert answered.event_type == "task.answer"
    assert answered.causation_id == "msg-q1"
    assert answered.payload["text"] == "the card provider"


def test_a_second_answer_threads_to_the_newest_still_open_question(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two open questions answer newest first; an answered question is skipped."""
    store = InMemoryStore()
    task = _task("15")
    store.save_task(task)
    _question(store, task, text="first?", mid="msg-q1")
    _question(store, task, text="still open?", mid="msg-q2")
    _patch_log(monkeypatch, store)

    assert cli.main(["answer", "15", "the second one"]) == 0
    capsys.readouterr()
    answering = next(e for e in store.events_for_task(task.id) if e.event_type == "task.answer")
    # the answer threads to *this* question's message id, not the first
    assert answering.payload["in_reply_to"] == "msg-q2"
    assert answering.causation_id == "msg-q2"


def test_no_question_waiting_says_so_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A needs:human issue with no recorded question is an honest answer."""
    store = InMemoryStore()
    task = _task("15")
    store.save_task(task)
    _patch_log(monkeypatch, store)

    assert cli.main(["answer", "15", "any words"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "dev-org answer: no question waits on #15."
    assert [e.event_type for e in store.events_for_task(task.id)] == []


def test_dry_run_names_the_question_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--dry-run answers neither: it names what would be answered (CLI-E12)."""
    store, task = _store_with_question()
    _patch_log(monkeypatch, store)

    assert cli.main(["answer", "--dry-run", "15", "a reply"]) == 0
    out = capsys.readouterr().out
    assert "would answer #15: a reply" in out
    assert "nothing was answered" in out
    assert [e.event_type for e in store.events_for_task(task.id)] == ["task.question"]


def test_a_placeholder_is_refused_with_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """A suggestion copied as it stands sends nothing (CLI-E13, CLI-R1)."""
    assert cli.main(["answer", "15", "<your answer>"]) == 2
    captured = capsys.readouterr()
    assert "is a placeholder, not an answer" in (captured.out + captured.err)


def test_json_names_the_result_object(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """--json prints one dev-org.result.v1 object with the issue and the count."""
    store, _task = _store_with_question()
    _patch_log(monkeypatch, store)

    assert cli.main(["answer", "--json", "15", "the card provider"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["schema"] == "dev-org.result.v1"
    assert payload["command"] == "answer"
    assert payload["issue"] == 15
    assert payload["done"] is True
    assert payload["dry_run"] is False
    assert payload["line"].startswith("answered #15 at ")
    assert payload["needs_you_count"] == 0
    assert payload["message_id"]


@pytest.mark.parametrize(
    ("found", "counted", "expected"), [(0, "unknown", None), (0, "at_least", None), (2, "at_least", 2)]
)
def test_json_gives_null_for_a_count_that_could_not_be_read(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    found: int,
    counted: str,
    expected: int | None,
) -> None:
    """A program reading --json never sees a 0 that only means the board or log was unread (BOX-R6)."""
    store, _task = _store_with_question()
    _patch_log(monkeypatch, store)
    after = status_module.IssueNow(lines=[], needs_you=found, counted=counted)
    monkeypatch.setattr(status_module, "issue_now", lambda _n: after)

    assert cli.main(["answer", "--json", "15", "the card provider"]) == 0

    assert json.loads(capsys.readouterr().out)["needs_you_count"] == expected


def test_an_issue_with_no_task_is_refused(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue the durable log does not name is ``no such issue``."""
    _patch_log(monkeypatch, InMemoryStore())

    assert cli.main(["answer", "99", "any words"]) == 1
    captured = capsys.readouterr()
    assert "#99 has no question recorded" in (captured.out + captured.err)
