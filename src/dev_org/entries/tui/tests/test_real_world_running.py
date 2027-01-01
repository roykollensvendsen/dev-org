"""Which deliveries the terminal view calls running, one path at a time (issue #2792).

``test_real_world_steps.py`` reads one long recorded trace. Here each rule has
a short trace of its own, so a failure names the rule that broke.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from dev_org.entries.tui import real_world
from dev_org.entries.tui.tests.complexity_door import complexity

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _ago(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def _record(kind: str, minutes: float, number: int = 10, **payload: object) -> dict[str, object]:
    """One line of the trace: what happened to which issue, and how long before now."""
    return {
        "event_type": kind,
        "occurred_at": _ago(minutes),
        "payload": {"external_id": f"GH-{number}", **payload},
    }


def _started(minutes: float, number: int = 10, **more: object) -> dict[str, object]:
    """What ``running`` answers for a delivery that started that many minutes ago."""
    return {"external_id": f"GH-{number}", "picked_at": _ago(minutes), **more}


PICKED = _record("loop.picked", 20)
QUIET = _record("loop.picked", 200)
NO_ISSUE: dict[str, object] = {"event_type": "loop.picked", "occurred_at": _ago(5), "payload": {}}
NO_PAYLOAD: dict[str, object] = {"event_type": "delivery.started", "task_id": "t-GH-10", "payload": None}
NO_TIME = {**PICKED, "occurred_at": None}
ENDED_BY_TASK: dict[str, object] = {
    "event_type": "delivery.ended",
    "task_id": "t-GH-10",
    "occurred_at": _ago(5),
}


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([], id="an empty trace"),
        pytest.param([NO_ISSUE], id="a start that names no issue"),
        pytest.param([_record("loop.skipped", 5)], id="only passed over"),
        pytest.param([_record("work.edited", 5)], id="work with no start"),
        pytest.param([_record("loop.engine_chosen", 5, engine="codex")], id="an engine with no start"),
        pytest.param([_record("loop.delivered", 5)], id="an end with no start"),
        pytest.param([PICKED, _record("loop.delivered", 5)], id="delivered"),
        pytest.param([PICKED, ENDED_BY_TASK], id="ended, named by its task"),
        pytest.param([QUIET], id="gone quiet"),
    ],
)
def test_nothing_runs(records: list[dict[str, object]]) -> None:
    """No delivery is open, so the answer is empty."""
    assert real_world.running(records, now=NOW) == {}


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        pytest.param([PICKED], _started(20), id="picked"),
        pytest.param([_record("delivery.started", 20)], _started(20), id="started"),
        pytest.param([NO_PAYLOAD], {"picked_at": None}, id="a start with no payload or time"),
        pytest.param([NO_TIME], {"external_id": "GH-10", "picked_at": None}, id="a start with no time"),
        pytest.param(
            [PICKED, _record("loop.engine_chosen", 19, engine="codex")],
            _started(20, engine="codex"),
            id="with its engine",
        ),
        pytest.param(
            [PICKED, _record("loop.engine_chosen", 19)], _started(20, engine=None), id="an unnamed engine"
        ),
        pytest.param([PICKED, _record("work.edited", 5)], _started(20), id="other work changes nothing"),
        pytest.param(
            [PICKED, _record("loop.delivered", 15), _record("loop.picked", 10)],
            _started(10),
            id="started again after its end",
        ),
    ],
)
def test_an_open_delivery_runs(records: list[dict[str, object]], expected: dict[str, object]) -> None:
    """A start without an end runs, and carries its own time and the engine chosen for it."""
    assert real_world.running(records, now=NOW) == {10: expected}


@pytest.mark.parametrize(
    ("records", "limits", "runs"),
    [
        pytest.param([_record("loop.picked", 60)], {"now": NOW}, [10], id="silent for just an hour"),
        pytest.param([_record("loop.picked", 61)], {"now": NOW}, [], id="silent for longer"),
        pytest.param([QUIET, _record("work.edited", 5)], {"now": NOW}, [10], id="heard from again"),
        pytest.param([QUIET, _record("loop.skipped", 5)], {"now": NOW}, [], id="a skip is no sign of life"),
        pytest.param([QUIET], {}, [10], id="silence is not judged without a time"),
        pytest.param([QUIET], {"now": NOW, "live": {10}}, [10], id="silent with a live process"),
        pytest.param([QUIET], {"now": NOW, "live": {11}}, [], id="another issue's live process"),
        pytest.param([PICKED], {"now": NOW, "closed": {10}}, [], id="a closed issue"),
        pytest.param([PICKED], {"closed": {10}}, [], id="a closed issue without a time"),
        pytest.param([PICKED], {"now": NOW, "closed": {11}}, [10], id="another issue closed"),
        pytest.param([PICKED], {"now": NOW, "closed": {10}, "live": {10}}, [], id="closed beats live"),
    ],
)
def test_silence_and_a_closed_issue_end_a_delivery(
    records: list[dict[str, object]],
    limits: dict[str, Any],
    runs: list[int],
) -> None:
    """An open delivery stops counting after an hour of silence, or once its issue is closed."""
    assert list(real_world.running(records, **limits)) == runs


def test_several_deliveries_keep_the_order_they_started_in() -> None:
    """One delivery's engine and end leave the others alone."""
    records = [
        _record("loop.picked", 30, 12),
        _record("loop.picked", 25, 11),
        _record("loop.picked", 20, 10),
        _record("loop.engine_chosen", 19, 10, engine="codex"),
        _record("loop.delivered", 5, 11),
    ]
    found = real_world.running(records, now=NOW)
    assert list(found.items()) == [(12, _started(30, 12)), (10, _started(20, engine="codex"))]


def test_reading_leaves_the_trace_as_it_was() -> None:
    """The engine is added to the answer, never to the record the view keeps and reads again."""
    start = _record("loop.picked", 20)
    real_world.running([start, _record("loop.engine_chosen", 19, engine="codex")], now=NOW)
    assert start == PICKED


def _functions() -> dict[str, ast.FunctionDef]:
    tree = ast.parse(pathlib.Path(real_world.__file__).read_text(encoding="utf-8"))
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


def _names(node: ast.AST) -> set[str]:
    return {part.id for part in ast.walk(node) if isinstance(part, ast.Name)}


def _reached_from(name: str, functions: dict[str, ast.FunctionDef]) -> set[str]:
    """The function and every other one in the file it uses, directly or through another."""
    reached: set[str] = set()
    left = {name}
    while left:
        found = left.pop()
        reached.add(found)
        left |= (_names(functions[found]) & functions.keys()) - reached
    return reached


def test_running_and_its_helpers_stay_within_complexity_ten() -> None:
    """Each counts at most 10, as the quality ratchet counts; a new helper is found by itself."""
    functions = _functions()
    steps = _reached_from("running", functions)
    assert len(steps) > 1, "running hands its work to no helper"
    scores = {name: complexity(functions[name]) for name in steps}
    assert {name: score for name, score in scores.items() if score > 10} == {}
