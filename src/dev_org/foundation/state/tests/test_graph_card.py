"""The card ``dev-org graph --detail`` prints for one issue, field by field.

Each case gives the card one kind of issue and compares the whole answer, so
every field, its wording and the order of the fields are pinned. The facts
come from the graph command's own ``build``, as they do in real use.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.commands import graph as graph_module
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.graph import graph_detail
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue

_AT = datetime(2026, 12, 17, 8, 30, tzinfo=UTC)

_WAITING = BoardIssue(
    external_id="3",
    title="Draw the door",
    labels=frozenset({"type:slice", "prio:high", "ready"}),
    body="## Depends on\n\n- #2\n- #1\n",
    dependencies={"2": "open", "1": "open"},
)
_RUNNING = BoardIssue(external_id="2", title="Build the wall", labels=frozenset({"ready", "prio:low"}))
_BARE = BoardIssue(external_id="1", title="Buy the bricks")
_BOARD = [_WAITING, _RUNNING, _BARE]


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_module, "_now", lambda: _AT.replace(minute=45))


def _event(event_type: str, payload: dict[str, object], minute: int) -> Event:
    return Event(
        id=f"e-{minute}",
        event_type=event_type,
        organization_id="o",
        project_id="p",
        task_id="t-GH-2",
        attempt_id="a-2",
        source="claude",
        occurred_at=_AT.replace(minute=minute),
        payload=payload,
    )


def _store() -> InMemoryStore:
    """Issue 3 waits on issue 2, which is being delivered, and on issue 1, which has no records."""
    store = InMemoryStore()
    store.save_dependency_graph({3: (1, 2)})
    store.save_task(Task(id="t-GH-2", organization_id="o", project_id="p", external_id="2", title="t"))
    store.save_attempt(
        Attempt(id="a-2", task_id="t-GH-2", status="running", agent_id="worker-2", started_at=_AT)
    )
    store.append_event(_event("session.started", {"lane": "1"}, 31))
    store.append_event(_event("pr.opened", {"pr": 77}, 32))
    store.append_event(_event("pr.checks", {"pr": 77, "outcome": "green"}, 40))
    return store


_WAITING_CARD = {
    "issue": "#3 Draw the door",
    "priority": "prio:high",
    "labels": "prio:high, ready, type:slice",
    "state": "waiting",
    "reason": "it is blocked by open dependencies #1, #2",
    "waits for": "#1, #2",
    "delivery": "none",
    "last event": "none",
    "pull request": "none",
}
_RUNNING_CARD = {
    "issue": "#2 Build the wall",
    "priority": "prio:low",
    "labels": "prio:low, ready",
    "state": "in work",
    "reason": "running",
    "waits for": "none",
    "delivery": "attempt a-2 (running) by worker-2, started 2026-12-17 08:30 UTC",
    "last event": "pr.checks at 2026-12-17 08:40 UTC",
    "pull request": "#77 open, checks green  https://github.com/roykollensvendsen/dev-org/pull/77",
}
_BARE_CARD = {
    "issue": "#1 Buy the bricks",
    "priority": "none",
    "labels": "none",
    "state": "waiting",
    "reason": "it is not labelled ready",
    "waits for": "none",
    "delivery": "none",
    "last event": "none",
    "pull request": "none",
}
#: With no store at all, what only the log can answer is unknown, not none.
_NO_STORE_CARD = _BARE_CARD | {"delivery": "unknown", "last event": "unknown", "pull request": "unknown"}


@pytest.mark.parametrize(
    ("number", "store", "expected"),
    [
        pytest.param(3, _store(), _WAITING_CARD, id="waiting"),
        pytest.param(2, _store(), _RUNNING_CARD, id="running"),
        pytest.param(1, _store(), _BARE_CARD, id="no labels, no records"),
        pytest.param(1, None, _NO_STORE_CARD, id="no labels, no store"),
    ],
)
def test_the_card_shows_the_same_fields_for_each_kind_of_issue(
    number: int, store: InMemoryStore | None, expected: dict[str, str]
) -> None:
    fields = graph_detail.card(number, _BOARD, store, graph_module.build(_BOARD, store))
    assert fields is not None
    assert list(fields.items()) == list(expected.items())


def test_only_an_issue_missing_from_the_board_has_no_card() -> None:
    store = _store()
    facts = graph_module.build(_BOARD, store)
    without_running = graph_module.build([_WAITING, _BARE], store)

    assert graph_detail.card(99, _BOARD, store, facts) is None
    assert graph_detail.card(2, [_WAITING, _BARE], store, facts) is None
    assert graph_detail.card(2, _BOARD, store, without_running) is None
    # A missing log is not a missing issue: the card is still built.
    assert graph_detail.card(1, _BOARD, None, graph_module.build(_BOARD, None)) == _NO_STORE_CARD


def test_the_card_code_stays_in_small_steps() -> None:
    source = pathlib.Path(graph_detail.__file__).read_text(encoding="utf-8")
    functions = [
        n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
    ]

    assert "card" in {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
    assert "noqa" not in source
