"""``show``, ``next`` and ``transcript`` ask only for the records they read (issue #2948).

The stand-in below offers the operations of the contracts it is given and
nothing else, so a command that reached for another kind of record would fail
with AttributeError.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.entries.cli import engine_label
from dev_org.entries.commands import next as next_module
from dev_org.entries.commands import transcript as transcript_module
from dev_org.entries.commands.next import _in_flight
from dev_org.entries.commands.status import show_gather, show_render
from dev_org.entries.commands.status.show_gather import _facts
from dev_org.entries.commands.transcript import _attempts_of
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import AttemptStore, EventStore, InMemoryStore, Store, TaskStore
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pytest

_START = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


class _Only:
    """Offers the operations of the given contracts from a full store, and no other."""

    def __init__(self, full: InMemoryStore, *contracts: type) -> None:
        for contract in contracts:
            for name in vars(contract):
                if not name.startswith("_"):
                    setattr(self, name, getattr(full, name))


def _event(number: int, event_type: str, attempt_id: str, payload: dict[str, object]) -> Event:
    """One event of issue 13, a few minutes later for each number."""
    at = _START + timedelta(minutes=10 * number)
    return Event(
        id=f"ev-{number}",
        event_type=event_type,
        organization_id="o-1",
        project_id="p-1",
        task_id="t-GH-13",
        attempt_id=attempt_id,
        source="acp",
        occurred_at=at,
        recorded_at=at,
        payload=payload,
    )


def _full_store() -> InMemoryStore:
    """Issue 13 failed once and now waits for an answer; issue 14 is running."""
    store = InMemoryStore()
    for number in ("13", "14"):
        store.save_task(
            Task(id=f"t-GH-{number}", organization_id="o-1", project_id="p-1", title=f"task {number}")
        )
    # The newest attempt is saved first, so the order is the command's own work.
    store.save_attempt(
        Attempt(id="a-2", task_id="t-GH-13", status="waiting", started_at=_START + timedelta(minutes=15))
    )
    store.save_attempt(
        Attempt(id="a-1", task_id="t-GH-13", status="failed", started_at=_START, ended_at=_START)
    )
    store.save_attempt(Attempt(id="a-3", task_id="t-GH-14", status="running", started_at=_START))
    usage: dict[str, object] = {
        "tokens_in": 1_000_000,
        "tokens_out": 0,
        "price_per_million_in": "2",
        "price_per_million_out": "4",
    }
    store.append_event(_event(1, "session.usage", "a-1", usage))
    store.append_event(_event(2, "session.started", "a-2", {"model": "a-model"}))
    store.append_event(_event(3, "task.question", "a-2", {"text": "Which colour?"}))
    return store


def _issue(number: str) -> BoardIssue:
    """An open issue as the board lists it."""
    return BoardIssue(external_id=number, title=f"task {number}", labels=frozenset({"ready"}))


def _names_of_the_whole_store(source: str) -> list[int]:
    """The lines that import ``Store``, or name it in code."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            named = any(alias.name == "Store" for alias in node.names)
        else:
            named = "Store" in (getattr(node, "id", None), getattr(node, "attr", None))
        if named:
            lines.append(cast("ast.stmt", node).lineno)
    return lines


def test_the_three_commands_do_not_name_the_whole_store() -> None:
    """No file of the three names the whole store, and what they name covers only the kinds they read."""
    assert _names_of_the_whole_store("from dev_org.foundation.state.store import Store\n") == [1]
    assert _names_of_the_whole_store("def run(kept: store.Store) -> None: ...\n") == [1]
    for module in (show_gather, next_module, transcript_module):
        source = pathlib.Path(str(module.__file__)).read_text(encoding="utf-8")
        assert _names_of_the_whole_store(source) == [], f"{module.__name__} names the whole Store"

    every_kind = {base for base in Store.__bases__ if base.__module__ == Store.__module__}
    kinds = {TaskStore, AttemptStore}
    assert kinds == set(show_gather.IssueRecords.__mro__) & every_kind
    assert kinds | {EventStore} == set(show_gather.ShownRecords.__mro__) & every_kind


def test_show_gathers_the_same_facts_from_only_the_records_it_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The facts of one issue are the same from three kinds of record as from all."""
    monkeypatch.setattr(show_gather, "_read_one_issue", lambda _repo, number: _issue(number))
    full = _full_store()
    fewer = cast("show_gather.ShownRecords", _Only(full, TaskStore, AttemptStore, EventStore))
    assert not hasattr(fewer, "get_session")

    facts = _facts(fewer, "13")

    assert [attempt.id for attempt in facts.attempts] == ["a-1", "a-2"]
    assert (facts.failed, facts.model, facts.you_asks) == (1, "a-model", "Which colour?")
    assert facts.cost is not None
    assert facts == _facts(full, "13")


def test_next_and_transcript_need_only_issues_and_attempts() -> None:
    """The running issues and an issue's attempts are found without any event."""
    fewer = cast("show_gather.IssueRecords", _Only(_full_store(), TaskStore, AttemptStore))
    assert not hasattr(fewer, "all_events")

    running = _in_flight([_issue("13"), _issue("14")], fewer)
    assert list(running) == ["14"]

    attempts = _attempts_of(fewer, "13")
    assert [attempt.id for attempt in attempts] == ["a-1", "a-2"]


def _shown(monkeypatch: pytest.MonkeyPatch, records: object) -> tuple[list[str], object, object]:
    """What ``show 13`` prints, and the claimed and per-phase parts of its ``--json``, from ``records``."""
    monkeypatch.setattr(show_gather, "_store", lambda: records)
    return (
        list(show_render.render(show_gather.gather("13", narrow=False))),
        show_gather.claimed_for("13"),
        show_gather.phase_costs_for("13"),
    )


def test_show_prints_the_same_text_and_json_parts_from_only_the_records_it_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``show`` prints the same page and ``--json`` record parts as from the whole store (issue #5959)."""
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, number: _issue(number))
    monkeypatch.setattr(show_gather, "_issue_of", _issue)
    monkeypatch.setattr(show_gather, "_now", lambda: _START + timedelta(hours=1))
    monkeypatch.setattr(engine_label, "hold_rule", lambda: lambda _issue: None)

    whole = _shown(monkeypatch, _full_store())
    fewer = _shown(monkeypatch, _Only(_full_store(), TaskStore, AttemptStore, EventStore))

    assert fewer == whole
    assert any("Which colour?" in line for line in whole[0])
