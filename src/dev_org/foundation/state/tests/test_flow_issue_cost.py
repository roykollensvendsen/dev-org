"""``dev-org flow`` says what a merged issue costs, phase by phase (LOG-R34, issue #5668)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest

from dev_org import cli
from dev_org.core.observe.flow.flow import FlowView
from dev_org.entries.cli import durable_store
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    from collections.abc import Callable

NOW = datetime.now(UTC)
#: The period the tests ask for, and a moment before it.
SINCE = NOW - timedelta(days=2)
IN_PERIOD = NOW - timedelta(hours=3)
BEFORE = NOW - timedelta(days=9)

#: Runs the real command over the given events, and gives what it printed.
type RunFlow = Callable[..., str]


@pytest.fixture
def run_flow(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> RunFlow:
    """The ``dev-org flow`` command, reading a log that holds only the given events."""

    def run(events: list[Event], *options: str) -> str:
        monkeypatch.setattr(durable_store, "open_store", lambda **_kw: _store(events))
        assert cli.main(["flow", "--since", SINCE.strftime("%Y-%m-%dT%H:%M"), *options]) == 0
        return capsys.readouterr().out

    return run


def _store(events: list[Event]) -> InMemoryStore:
    store = InMemoryStore()
    for event in events:
        store.append_event(event)
    return store


def _event(kind: str, task: str, at: datetime, **payload: object) -> Event:
    return Event(
        id=f"ev-{uuid4().hex}",
        event_type=kind,
        organization_id="o-1",
        project_id="p-1",
        task_id=task,
        source="dev-org",
        occurred_at=at,
        payload=payload,
    )


def _used(issue: int, dollars: str | None, *, phase: str = "work", at: datetime = IN_PERIOD) -> Event:
    """One session that cost ``dollars``: a million tokens in at that price; None has no price."""
    return _event(
        "session.usage",
        f"t-GH-{issue}",
        at,
        phase=phase,
        tokens_in=1_000_000,
        tokens_out=0,
        price_per_million_in=dollars,
        price_per_million_out=dollars,
        price_currency="USD",
    )


def _merged(issue: int, at: datetime = IN_PERIOD) -> Event:
    """The record the merge pass writes: no task, and the issue only in the payload."""
    return _event("pr.merged", "", at, pr=str(issue + 1000), issue=str(issue))


def _line(text: str, start: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(start))


def _phase_lines(text: str) -> list[str]:
    """The rows after the merged issue's cost row that name a phase, in printed order."""
    return [line for line in text.splitlines() if line.startswith("cost ") and "merged issue" not in line]


def test_flow_gives_the_median_cost_of_a_merged_issue(run_flow: RunFlow) -> None:
    """Every attempt counts, also one before the period; an issue merged outside it does not."""
    events = [
        _used(1, "1.00", at=BEFORE),  # a first attempt that failed
        _used(1, "2.00", phase="fix"),
        _merged(1),
        _used(2, "5.00"),
        _merged(2),
        _used(3, "0.50"),
        _merged(3),
        _used(4, "90.00", at=BEFORE),
        _merged(4, at=BEFORE),
        _used(5, "80.00"),  # not merged yet
    ]
    assert _line(run_flow(events), "cost of a merged issue") == (
        "cost of a merged issue: median USD 3.00 over 3"
    )


def test_flow_gives_the_cost_of_each_phase_in_text_and_json(run_flow: RunFlow) -> None:
    """Both forms name the same phases and money, counted over the period alone."""
    events = [
        _used(1, "1.25"),
        _used(2, "2.00"),
        _used(1, "0.40", phase="fix"),
        _used(1, None, phase="fix"),
        _used(2, None, phase="review"),
        _used(1, "70.00", at=BEFORE),
    ]
    assert _phase_lines(run_flow(events)) == [
        "cost of work: USD 3.25",
        "cost of fix: at least USD 0.40",
        "cost of review: unknown",
        "cost of unstick: no record",
    ]
    report: dict[str, Any] = json.loads(run_flow(events, "--json"))
    assert report["schema"] == "dev-org.flow.v1"
    assert report["cost"]["phases"] == {
        "fix": {"cost": [{"currency": "USD", "amount": "0.40"}], "unknown_records": 1},
        "review": {"cost": None, "unknown_records": 1},
        "work": {"cost": [{"currency": "USD", "amount": "3.25"}], "unknown_records": 0},
    }


def test_an_unknown_cost_is_named_and_never_zero(run_flow: RunFlow) -> None:
    """One session without a price, or no session at all, leaves the issue out and says so."""
    known = [_used(1, "4.00"), _merged(1)]
    unknown = [_used(2, "1.00"), _used(2, None), _merged(2), _merged(3)]

    assert _line(run_flow([*known, *unknown]), "cost of a merged issue") == (
        "cost of a merged issue: median USD 4.00 over 1; 2 left out, cost unknown"
    )
    assert _line(run_flow(unknown), "cost of a merged issue") == (
        "cost of a merged issue: median unknown over 0; 2 left out, cost unknown"
    )
    report = json.loads(run_flow(unknown, "--json"))
    assert report["cost"]["merged_issue"] == {"median": None, "count": 0, "unknown": 2}


def test_a_record_without_tokens_is_unknown_too(run_flow: RunFlow) -> None:
    """A price alone gives no cost: tokens the engine did not report are not 0."""
    silent = _used(1, "4.00")
    silent.payload["tokens_in"] = None
    text = run_flow([silent, _merged(1)])
    assert "median unknown over 0; 1 left out, cost unknown" in text
    assert _phase_lines(text) == ["cost of work: unknown", "cost of fix, review, unstick: no record"]


def test_every_named_phase_comes_first_in_a_delivery_s_order(run_flow: RunFlow) -> None:
    """The four phases of LOG-R34 keep their place, and a phase they do not name follows them."""
    events = [_used(1, "1.00", phase="unstick"), _used(1, "2.00", phase=""), _used(2, "3.00", phase="review")]
    assert _phase_lines(run_flow(events)) == [
        "cost of review: USD 3.00",
        "cost of unstick: USD 1.00",
        "cost of unnamed: USD 2.00",
        "cost of work, fix: no record",
    ]


def test_a_period_with_nothing_in_it_reads_unknown(run_flow: RunFlow) -> None:
    text = run_flow([])
    assert _line(text, "cost of a merged issue") == "cost of a merged issue: median unknown over 0"
    assert _line(text, "cost by phase") == "cost by phase: unknown"


@pytest.mark.parametrize(
    ("merge", "count"),
    [
        pytest.param(_event("pr.merged", "t-GH-7", IN_PERIOD, pr="70"), 1, id="its own task"),
        pytest.param(_event("pr.merged", "", IN_PERIOD, pr=70, issue="GH-7"), 1, id="the issue"),
        pytest.param(_event("pr.merged", "", IN_PERIOD, pr=70), 1, id="only the pull request"),
        pytest.param(_event("pr.merged", "", IN_PERIOD, pr="99"), 0, id="a pull request for no issue"),
    ],
)
def test_a_merge_is_joined_to_its_issue_by_what_it_names(merge: Event, count: int) -> None:
    """The merge records in the log name their issue in three ways, and a stray one in none."""
    opened = _event("pr.opened", "t-GH-7", IN_PERIOD, pr="70", issue="GH-7")
    report: dict[str, Any] = FlowView(store=_store([opened, _used(7, "1.00"), merge, merge])).report()
    assert report["cost"]["merged_issue"]["count"] == count
    assert report["cost"]["merged_issue"]["unknown"] == 0
