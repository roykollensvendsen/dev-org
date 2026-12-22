"""``answer`` asks only for the issues and the event log (issue #2953).

The stand-in below is cut from the shared contracts of those two kinds of
record, so a command that reached for another kind would fail with
AttributeError.
"""

from __future__ import annotations

import ast
import inspect
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, get_protocol_members

from dev_org import cli, service
from dev_org.agents.protocol import ATTEMPT_ENV
from dev_org.commands import answer as answer_module
from dev_org.commands import status as status_module
from dev_org.state.models import Event, Task
from dev_org.state.store import EventStore, InMemoryStore, TaskStore

if TYPE_CHECKING:
    import pytest

_ASKED_AT = datetime(2026, 12, 2, 9, 31, tzinfo=UTC)


def _operations(*contracts: type) -> set[str]:
    """The names of every operation the contracts offer."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _names_the_whole_store(source: str) -> bool:
    """Whether a source file imports ``Store``, or reaches it through a module."""
    nodes = list(ast.walk(ast.parse(source)))
    imported = {alias.name for node in nodes if isinstance(node, ast.ImportFrom) for alias in node.names}
    reached = {node.attr for node in nodes if isinstance(node, ast.Attribute)}
    return "Store" in imported | reached


def _store_with_a_question() -> InMemoryStore:
    """A full store where the worker on issue 15 waits for an answer."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-15", organization_id="o-1", project_id="p-1", title="a task"))
    store.append_event(
        Event(
            id="ev-1",
            event_type="task.question",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-GH-15",
            source="channel:worker",
            occurred_at=_ASKED_AT,
            recorded_at=_ASKED_AT,
            payload={"from_role": "worker", "text": "Which colour?", "message_id": "msg-q1"},
        )
    )
    return store


def test_answer_does_not_take_the_whole_store() -> None:
    """The file never names the whole store, and asks for issues and events alone."""
    assert _names_the_whole_store("from dev_org.state.store import Store\n")
    assert _names_the_whole_store("def run(kept: store.Store) -> None: ...\n")
    source = Path(inspect.getfile(answer_module)).read_text(encoding="utf-8")
    assert not _names_the_whole_store(source)

    assert _operations(answer_module.AnswerRecords) == _operations(TaskStore, EventStore)


def test_answer_needs_only_issues_and_events(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The typed command finds the open question and records its answer."""
    full = _store_with_a_question()
    narrow = SimpleNamespace(**{name: getattr(full, name) for name in _operations(TaskStore, EventStore)})
    assert not hasattr(narrow, "attempts_for_task")
    # The operator types this command; an engine that runs the tests is refused it.
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setattr(service, "_durable_store", lambda: narrow)
    monkeypatch.setattr(service, "_delivery_sink", lambda: None)
    # The closing count is the status view's own reading, not this command's.
    monkeypatch.setattr(status_module, "needs_you_count", lambda: 0)

    assert cli.main(["answer", "15", "Blue."]) == 0

    assert capsys.readouterr().out.startswith("answered #15 at ")
    question, answer = full.events_for_task("t-GH-15")
    assert (question.event_type, answer.event_type) == ("task.question", "task.answer")
    assert answer.causation_id == "msg-q1"
    assert (answer.payload["to_role"], answer.payload["text"]) == ("worker", "Blue.")
