"""Which messages a conversation between sessions returns, and in which order (issue #2758).

A conversation is read back from the event log, from either the question's
event id or its message id. The log here holds a question, its answers, and
events that must stay out of the conversation.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.run.sessions import comm
from dev_org.core.run.sessions.comm import SessionComms
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.store import InMemoryStore

_NOON = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _event(event_id: str, kind: str, *, minute: int = 0, cause: str | None = None, **payload: str) -> Event:
    """One event on the log, ``minute`` minutes past noon."""
    moment = _NOON + timedelta(minutes=minute)
    return Event(
        id=event_id,
        event_type=kind,
        organization_id="o-1",
        project_id="p-1",
        task_id="t-1",
        source="test",
        occurred_at=moment,
        recorded_at=moment,
        causation_id=cause,
        payload=payload,
    )


def _thread(thread_id: str, *events: Event) -> list[str]:
    """The ids of the events in the conversation, read from a log of ``events``."""
    store = InMemoryStore()
    for event in events:
        store.append_event(event)
    return [event.id for event in SessionComms(store=store).thread(thread_id=thread_id)]


#: Appended newest first, so the order returned is never just the log's own.
_LOG = (
    _event("e-handover", "task.handover.request", minute=3, cause="m-q", message_id="m-h"),
    _event("e-reply", "task.answer", minute=2, message_id="m-r", in_reply_to="m-q"),
    _event("e-question", "task.question", minute=1, message_id="m-q"),
    _event("e-other", "task.question", minute=1, message_id="m-other"),
    _event("e-other-reply", "task.answer", minute=2, message_id="m-o", in_reply_to="m-other"),
    _event("e-not-a-message", "task.started", minute=2, cause="m-q", message_id="m-q"),
)
_CONVERSATION = ["e-question", "e-reply", "e-handover"]


def test_a_thread_is_found_from_the_questions_event_id() -> None:
    assert _thread("e-question", *_LOG) == _CONVERSATION


def test_a_thread_is_found_from_the_questions_message_id() -> None:
    assert _thread("m-q", *_LOG) == _CONVERSATION


def test_a_question_without_a_message_id_is_known_by_its_event_id() -> None:
    question = _event("e-bare", "task.question")
    answer = _event("e-reply", "task.answer", minute=1, in_reply_to="e-bare")
    assert _thread("e-bare", answer, question) == ["e-bare", "e-reply"]


@pytest.mark.parametrize("thread_id", ["m-unknown", "e-not-a-message"])
def test_an_id_no_message_has_gives_an_empty_thread(thread_id: str) -> None:
    assert _thread(thread_id, *_LOG) == []


def test_two_messages_with_the_same_time_are_ordered_by_event_id() -> None:
    question = _event("e-question", "task.question", message_id="m-q")
    first = _event("e-a", "task.answer", minute=1, in_reply_to="m-q")
    second = _event("e-b", "task.answer", minute=1, in_reply_to="m-q")
    expected = ["e-question", "e-a", "e-b"]
    assert _thread("m-q", second, first, question) == expected
    assert _thread("m-q", first, second, question) == expected


def test_every_way_into_and_through_a_thread_is_pinned() -> None:
    """The four answers issue #2758 names, on one log: event id, message id, unknown, same time."""
    tied = _event("e-a-tie", "task.answer", minute=3, in_reply_to="m-q")
    log = (*_LOG, tied)
    expected = ["e-question", "e-reply", "e-a-tie", "e-handover"]
    found = [_thread(seed, *log) for seed in ("e-question", "m-q", "m-unknown")]
    assert found == [expected, expected, []]


def test_no_function_here_passes_complexity_ten() -> None:
    """Reading a message's ids and deciding whether it belongs stay apart from the walk."""
    tree = ast.parse(pathlib.Path(comm.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert "thread" in found
    assert {name: score for name, score in found.items() if score > 10} == {}
