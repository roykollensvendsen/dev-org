"""The terminal view reads the same running work from a recorded trace (issue #2786).

The trace below holds a delivery that runs, one that ended and several that
were only half recorded. The expected answers were written against the two
long functions that read it, before they were split into steps.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from dev_org.entries.tui import real_world
from dev_org.entries.tui.tests.complexity_door import complexity
from dev_org.entries.tui.world import Hub, Issue, Machine, Session

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _ago(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def _record(kind: str, number: int, minutes: float, **payload: object) -> dict[str, object]:
    """One line of the trace: what happened to which issue, and how long before now."""
    return {
        "event_type": kind,
        "occurred_at": _ago(minutes),
        "payload": {"external_id": f"GH-{number}", **payload},
    }


def _trace() -> list[dict[str, object]]:
    """A recorded trace, oldest first; issue 13 has gone quiet without an end."""
    return [
        _record("loop.picked", 13, 200, title="Quiet", priority="P3"),
        _record("loop.engine_chosen", 10, 51, engine="too-early"),
        _record("loop.picked", 10, 50, title="Running", priority="P1", lane="b"),
        _record("loop.engine_chosen", 10, 49, engine="claude-code"),
        _record("loop.picked", 11, 48, title="Ended"),
        {"event_type": "delivery.ended", "task_id": "t-GH-11", "occurred_at": _ago(40)},
        _record("loop.engine_chosen", 11, 39, engine="too-late"),
        # Half recorded: a start with no payload or time, an end with no start, a line naming no issue.
        {"event_type": "delivery.started", "task_id": "t-GH-12", "payload": None},
        _record("loop.delivered", 14, 30),
        {"event_type": "loop.picked", "occurred_at": _ago(29)},
        {"event_type": "pr.merged", "occurred_at": _ago(28), "payload": {"pr": 7}},
        # A skip is not a sign of life, so issue 13 stays quiet.
        _record("loop.skipped", 13, 5, reason="already running", title="Quiet", priority="P3"),
        _record("loop.skipped", 10, 5, reason="already running", title="Running"),
        _record("loop.skipped", 15, 4, reason="depends on #10", title="Waits", priority="P0"),
        _record("loop.skipped", 16, 4),
        _record("loop.skipped", 17, 3, reason="the model engine is full", title="Next", priority="high"),
    ]


RUNNING: dict[int, dict[str, object]] = {
    10: {
        "external_id": "GH-10",
        "title": "Running",
        "priority": "P1",
        "lane": "b",
        "picked_at": _ago(50),
        "engine": "claude-code",
    },
    12: {"picked_at": None},
}
QUIET: dict[int, dict[str, object]] = {
    13: {"external_id": "GH-13", "title": "Quiet", "priority": "P3", "picked_at": _ago(200)}
}


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        ({"now": NOW}, RUNNING),
        ({}, QUIET | RUNNING),
        ({"now": NOW, "live": {13}}, QUIET | RUNNING),
        ({"now": NOW, "live": {10, 13}, "closed": {10, 13}}, {12: RUNNING[12]}),
        ({"closed": {12}}, QUIET | {10: RUNNING[10]}),
    ],
)
def test_the_recorded_trace_gives_the_same_running_work(
    limits: dict[str, Any], expected: dict[int, dict[str, object]]
) -> None:
    """The same deliveries, in the order they started, whichever limits the caller sets."""
    found = real_world.running(_trace(), **limits)
    assert list(found.items()) == list(expected.items())


def test_only_signs_of_life_keep_a_delivery_running() -> None:
    """Sixty minutes of silence is still running; any event but a skip starts the hour again."""
    start = _record("loop.picked", 13, 200)
    assert list(real_world.running([start, _record("work.edited", 13, 60)], now=NOW)) == [13]
    assert real_world.running([start, _record("work.edited", 13, 61)], now=NOW) == {}
    assert real_world.running([start, _record("loop.skipped", 13, 1)], now=NOW) == {}


def test_a_second_start_replaces_the_first() -> None:
    """The later start's own record counts, and the engine chosen for the first is gone."""
    records = [
        _record("loop.picked", 10, 50, title="First"),
        _record("loop.engine_chosen", 10, 49, engine="claude-code"),
        _record("loop.picked", 10, 20, title="Second"),
    ]
    again = {10: {"external_id": "GH-10", "title": "Second", "picked_at": _ago(20)}}
    assert real_world.running(records, now=NOW) == again


def test_the_recorded_trace_builds_the_same_world() -> None:
    """Every part of the view's data is as recorded, the order of its rows included."""
    world = real_world.build(_trace(), now=NOW, project="shop", lanes=3, zone=UTC)
    parts = dict(vars(world))
    del parts["rng"]
    events = parts.pop("events")
    assert parts == {
        "real": True,
        "clock": 12 * 60,
        "places": {},
        "machines": [Machine("hub", "this machine", 3, busy=2)],
        "hubs": [Hub("shop", "hub", "this machine", "", 3, 0.0, 0.0, "", 1)],
        "issues": [
            Issue("shop", 13, "Quiet", "waiting", prio=3, why="already running"),
            Issue("shop", 15, "Waits", "waiting", prio=0, why="depends on #10"),
            Issue("shop", 16, "", "waiting"),
            Issue("shop", 17, "Next", "ready", why="the model engine is full"),
            Issue("shop", 10, "Running", "running", prio=1),
            Issue("shop", 12, "", "running"),
        ],
        "sessions": [
            Session("shop", 10, "hub", "this machine", "b", "claude-code", minutes=50.0),
            Session("shop", 12, "hub", "this machine", "a", "", minutes=0.0),
        ],
        "idle": {"shop": 0},
        "moves": [],
        "needs": [],
        "banner": None,
    }
    assert [(row[0], row[2].plain, row[4]) for row in events][-2:] == [
        ("11:56", "shop#16", "not picked"),
        ("11:57", "shop#17", "not picked: the model engine is full"),
    ]
    assert len(events) == 12


def test_no_function_that_reads_the_trace_is_over_ten() -> None:
    """Each step counts at most 10, as the quality ratchet counts."""
    tree = ast.parse(pathlib.Path(real_world.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"running", "build"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
