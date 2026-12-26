"""Tests for picking from the stored tasks when GitHub is down (issue #4301)."""

from __future__ import annotations

from dev_org.core.backlog_fallback import FALLBACK, MAX_STORED_AGE_S, stored_candidates
from dev_org.core.backlog_graph.graph import BacklogGraph
from dev_org.state.models import BacklogTask


def _graph() -> BacklogGraph:
    first = BacklogTask(id="a", title="first", author="roy")
    second = BacklogTask(id="b", title="second", author="roy", dependencies=["a"])
    done = BacklogTask(id="c", title="done", author="roy", status="closed")
    return BacklogGraph.of([second, done, first])


def _run(read):  # type: ignore[no-untyped-def]
    events: list[tuple[str, dict[str, object]]] = []
    got = stored_candidates(read, "gh down", lambda kind, data: events.append((kind, data)))
    return got, events


def test_failed_read_picks_stored_open_tasks_in_order() -> None:
    got, events = _run(lambda: (_graph(), 60.0))
    assert [task_id for task_id, _ in got] == ["a", "b"]
    assert events == [(FALLBACK, {"error": "gh down", "age_s": 60.0, "used": True})]


def test_stale_empty_or_unreachable_store_gives_none() -> None:
    stale, stale_events = _run(lambda: (_graph(), MAX_STORED_AGE_S + 1.0))
    empty, empty_events = _run(lambda: (BacklogGraph.of([]), 1.0))

    def broken() -> tuple[BacklogGraph, float]:
        message = "no store"
        raise OSError(message)

    gone, gone_events = _run(broken)
    assert stale == empty == gone == []
    assert [e[1]["used"] for e in stale_events + empty_events + gone_events] == [False, False, False]
