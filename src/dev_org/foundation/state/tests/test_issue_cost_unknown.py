"""A usage record without tokens or a price costs ``unknown``, never 0 (LOG-R34, BOX-R6, issue #5939).

The cost of an issue is added up over all its attempts and phases. A record
that cannot be priced must not count as 0 there, or the issue looks cheaper
than it was and the median of ``dev-org flow`` is wrong. These tests run the
real ``flow`` and ``show`` commands over a log that holds only the given
records; the board is a stand-in.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.core.delivery.steps.delivery import pricing
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import show as show_command
from dev_org.entries.commands.status import show_gather
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from collections.abc import Callable

_NOW = datetime.now(UTC)
_MODEL = "engy/deepseek-v4-flash-0731"


def _usage(index: int, **changes: object) -> Event:
    """Issue 13's ``index``-th usage record: a million tokens in at USD 2.00 a million."""
    payload: dict[str, object] = {
        "phase": "work",
        "model": _MODEL,
        "tokens_in": 1_000_000,
        "tokens_out": 0,
        "price_per_million_in": "2.00",
        "price_per_million_out": "2.00",
        "price_currency": "USD",
    }
    payload.update(changes)
    at = _NOW - timedelta(hours=3, minutes=-index)
    return Event(
        id=f"ev-{index}",
        event_type="session.usage",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-GH-13",
        source="dev-org",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def _work_cost(flow_text: str) -> str:
    """The ``cost of work`` row, read as ``work <cost>``; each phase has its own row."""
    row = next(line for line in flow_text.splitlines() if line.startswith("cost of work: "))
    return "work " + row.removeprefix("cost of work: ")


def _store(events: list[Event]) -> InMemoryStore:
    store = InMemoryStore()
    for event in events:
        store.append_event(event)
    return store


#: Runs the real ``dev-org flow`` over the given events, and gives what it printed.
type RunFlow = Callable[..., str]


@pytest.fixture
def run_flow(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> RunFlow:
    """What ``dev-org flow`` over the last day prints for a log of ``events``."""

    def run(events: list[Event], *options: str) -> str:
        monkeypatch.setattr(durable_store, "open_store", lambda **_kw: _store(events))
        since = (_NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        assert cli.main(["flow", "--since", since, *options]) == 0
        return capsys.readouterr().out

    return run


def _show_cost(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], events: list[Event]
) -> str:
    """The ``cost`` row ``dev-org show 13`` prints for a log of ``events``."""
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset({"type:slice"}))
    store = _store(events)
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    begun = _NOW - timedelta(hours=4)
    store.save_attempt(Attempt(id="a-1", task_id="t-GH-13", status="failed", started_at=begun, ended_at=_NOW))
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: issue)
    monkeypatch.setattr(show_gather, "_store", lambda: store)
    monkeypatch.setattr(show_command, "_board_or_graph", lambda _repo, _n: ({"issue": 13}, False))
    monkeypatch.setattr(board_wiring, "show_pull_requests", object)
    assert cli.main(["show", "13"]) == 0
    return next(line for line in capsys.readouterr().out.splitlines() if line.startswith("cost "))


@pytest.mark.parametrize(
    "missing",
    [{"price_per_million_in": None}, {"price_per_million_out": None}, {"tokens_in": None}],
    ids=["no price in", "no price out", "no tokens"],
)
def test_a_record_without_a_price_has_an_unknown_cost(
    missing: dict[str, object],
    run_flow: RunFlow,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC1: a record without a price, or without tokens, is ``null`` in JSON and ``unknown`` in text."""
    lacking = [_usage(1, **missing)]
    report: dict[str, Any] = json.loads(run_flow(lacking, "--json"))
    assert report["cost"]["phases"]["work"] == {"cost": None, "unknown_records": 1}
    assert _work_cost(run_flow(lacking)) == "work unknown"
    assert _show_cost(monkeypatch, capsys, lacking).split()[1:] == ["unknown"]


def test_an_issue_sum_with_an_unknown_record_reads_at_least_the_known_part(
    run_flow: RunFlow, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: two known records of USD 2.00 and one without a price read ``at least USD 4.00``."""
    events = [_usage(1), _usage(2, price_per_million_out=None), _usage(3)]
    assert _show_cost(monkeypatch, capsys, events).split(maxsplit=1)[1] == "at least USD 4.00"
    assert _work_cost(run_flow(events)) == "work at least USD 4.00"


def test_an_old_cost_keeps_the_price_stored_in_its_record(
    run_flow: RunFlow, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: the cost is the tokens times the record's own price; a new price table changes nothing."""
    raised = pricing.ModelPrice("USD", Decimal(90), Decimal(90), "a later sheet")
    monkeypatch.setattr("dev_org.core.delivery.steps.delivery.pricing._MODEL_PRICES", {_MODEL: raised})
    assert pricing.model_price(_MODEL) == raised
    report: dict[str, Any] = json.loads(run_flow([_usage(1)], "--json"))
    assert report["cost"]["phases"]["work"]["cost"] == [{"currency": "USD", "amount": "2.00"}]
    assert _show_cost(monkeypatch, capsys, [_usage(1)]).split(maxsplit=1)[1] == "USD 2.00"
