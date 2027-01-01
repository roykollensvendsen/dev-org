"""The follow view reads the recorded events in small steps, none over ten (issue #2589)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.state.trace_records import trace
from dev_org.service.journal.follow import steps

_KEY: tuple[str, str | None] = ("t-GH-1", "a-1")
_AT = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
#: What an earlier refresh already knew about the delivery.
_EARLIER = {"lane": "a", "node": "local", "pr": "7"}


def _event(kind: str, payload: dict[str, object], *, task: str | None = _KEY[0]) -> Event:
    return Event(
        id=f"ev-{kind}",
        event_type=kind,
        organization_id="o-1",
        project_id="p-1",
        task_id=task,
        attempt_id=_KEY[1],
        source="test",
        payload=payload,
        occurred_at=_AT,
    )


@pytest.mark.parametrize(
    ("event", "alone", "after_earlier"),
    [
        (_event("loop.picked", {"lane": "b"}), {"lane": "b"}, _EARLIER | {"lane": "b"}),
        (_event("loop.picked", {"lane": 2}), {}, _EARLIER),
        (
            _event("session.started", {"node": "far", "model": "m"}),
            {"node": "far"},
            _EARLIER | {"node": "far"},
        ),
        (_event("session.started", {"node": None}), {}, _EARLIER),
        (_event("pr.opened", {"pr": 8}), {"pr": "8"}, _EARLIER | {"pr": "8"}),
        (_event("pr.opened", {"pr": "9"}), {"pr": "9"}, _EARLIER | {"pr": "9"}),
        (_event("pr.opened", {}), {}, _EARLIER),
        # An end frees the lane; the machine and the pull request are still named.
        (_event("loop.delivered", {"lane": "a"}), {}, {"node": "local", "pr": "7"}),
        (_event("loop.failed", {}), {}, {"node": "local", "pr": "7"}),
        (_event("task.progress", {"lane": "b", "node": "far", "pr": 8}), {}, _EARLIER),
    ],
)
def test_each_kind_of_event_gives_the_same_facts_as_before(
    event: Event, alone: dict[str, str], after_earlier: dict[str, str]
) -> None:
    """The lane, machine and pull request, from one event alone and on top of an earlier refresh."""
    assert steps._follow_context([event]) == {_KEY: alone}  # noqa: SLF001 - the reading under test
    prior = {_KEY: dict(_EARLIER)}
    assert steps._follow_context([event], prior=prior) == {_KEY: after_earlier}  # noqa: SLF001
    assert prior == {_KEY: _EARLIER}


def test_an_event_without_a_task_tells_nothing() -> None:
    event = _event("loop.picked", {"lane": "b"}, task=None)
    assert steps._follow_context([event], prior={_KEY: _EARLIER}) == {_KEY: _EARLIER}  # noqa: SLF001


@pytest.mark.parametrize(
    ("kind", "payload", "words"),
    [
        ("task.progress", {"files": ["a.py"], "text": "hello"}, "touched a.py"),
        ("task.progress", {}, ""),
        ("loop.delivered", {"text": "hello"}, "delivered"),
        ("loop.delivered", {"work": "not a table"}, "delivered"),
        (
            "loop.delivered",
            {"work": {"commits": 2, "diff": {"files": 5, "additions": 120, "deletions": 30}}},
            "delivered 2 commits, 5 files, +120/-30",
        ),
        ("session.started", {"text": "hello"}, "session started"),
        (
            "loop.restart_wait",
            {"waiting": [4, 5], "waited_for_s": 9},
            "restart waits for #4, #5 to stop writing;  (9s)",
        ),
        ("loop.restart_wait", {}, "restart waits for the running delivery to stop writing; "),
        ("loop.note", {"text": f"  {'x' * 130}  "}, "x" * 120),
        ("loop.note", {"text": "   "}, ""),
        ("loop.note", {"text": 3}, ""),
        ("loop.note", {}, ""),
    ],
)
def test_each_kind_of_event_is_told_in_the_same_words_as_before(
    kind: str, payload: dict[str, object], words: str
) -> None:
    assert steps._event_insight(_event(kind, payload)) == words  # noqa: SLF001 - the reading under test


def test_no_function_that_reads_follow_events_is_over_ten() -> None:
    counts: dict[str, int] = {}
    for module in (steps, trace):
        path = Path(str(module.__file__))
        facts = PythonAdapter().read(path.parents[2], path)
        counts |= {f"{path.name}:{found.name}": found.complexity or 0 for found in facts.functions or ()}
    split = {"steps.py:_follow_context", "steps.py:_event_insight", "trace.py:_ingest_trace_record"}
    assert split <= counts.keys()
    assert {name: count for name, count in counts.items() if count > 10} == {}


def _record(kind: str, **fields: object) -> dict[str, object]:
    return {"event_type": kind, "task_id": "t-1", "occurred_at": _AT.isoformat(), **fields}


def _attempts(store: InMemoryStore) -> list[tuple[str, str]]:
    return [(attempt.id, attempt.status) for attempt in store.attempts_for_task("t-1")]


def test_a_trace_record_without_a_task_is_skipped() -> None:
    store = InMemoryStore()
    assert trace._ingest_trace_record({"event_type": "loop.idle"}, store) == 0  # noqa: SLF001
    assert store.get_task("") is None


def test_the_first_trace_record_of_a_task_sets_its_scope() -> None:
    store = InMemoryStore()
    first = _record("loop.picked", organization_id="o", project_id="p", title="Fix it")
    assert trace._ingest_trace_record(first, store) == 1  # noqa: SLF001
    assert trace._ingest_trace_record(_record("task.progress", title="Other"), store) == 1  # noqa: SLF001
    task = store.get_task("t-1")
    assert task is not None
    assert (task.organization_id, task.project_id, task.title, task.priority) == ("o", "p", "Fix it", "P2")


def test_a_trace_task_without_a_title_is_named_by_its_id() -> None:
    store = InMemoryStore()
    trace._ingest_trace_record(_record("loop.picked"), store)  # noqa: SLF001
    task = store.get_task("t-1")
    assert task is not None
    assert (task.organization_id, task.project_id, task.title) == ("", "", "t-1")


def test_each_trace_record_joins_the_same_attempt_as_before() -> None:
    """A record without an attempt joins the newest one; an end closes them all."""
    store = InMemoryStore()

    def after(kind: str, **fields: object) -> list[tuple[str, str]]:
        trace._ingest_trace_record(_record(kind, **fields), store)  # noqa: SLF001
        return _attempts(store)

    assert after("loop.picked") == [("a-t-1", "running")]
    both = [("a-t-1", "running"), ("a-2", "running")]
    assert after("session.started", attempt_id="a-2") == both
    assert after("task.progress", attempt_id="a-2") == both
    assert after("task.progress", attempt_id="") == both
    assert after("loop.delivered") == [("a-t-1", "completed"), ("a-2", "completed")]
    joined = [(event.event_type, event.attempt_id) for event in store.events_for_task("t-1")]
    assert joined == [
        ("loop.picked", "a-t-1"),
        ("session.started", "a-2"),
        ("task.progress", "a-2"),
        ("task.progress", "a-2"),
        ("loop.delivered", "a-2"),
    ]
