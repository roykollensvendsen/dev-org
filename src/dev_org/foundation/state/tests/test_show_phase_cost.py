"""``dev-org show`` gives an issue's claimed cost phase by phase (issue #5911, LOG-R34).

Each phase that recorded ``session.usage`` gets one ``phase`` row with the
tokens and money the engine claimed, summed over every attempt; a phase with
no record reads ``unknown``, never 0. ``--json`` carries the same rows as the
added ``cost_by_phase`` list. The board and the log are stand-ins; the reading
and the writing are the command's own.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import show as show_command
from dev_org.entries.commands.status import show_gather, show_phase_cost
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pytest

_START = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)


def _usage(phase: str, tokens_in: int, amount: str) -> dict[str, object]:
    """One session's usage record in ``phase``, its money in USD."""
    return {
        "phase": phase,
        "tokens_in": tokens_in,
        "tokens_out": 1_000,
        "money": {"amount": amount, "currency": "USD"},
    }


#: Two work sessions over two attempts, and one fix session; no review, no unstick.
_RECORDS: tuple[tuple[str, dict[str, object]], ...] = (
    ("a-1", _usage("work", 29_000, "0.09")),
    ("a-2", _usage("work", 9_000, "0.03")),
    ("a-2", _usage("fix", 4_000, "0.02")),
)


def _store() -> InMemoryStore:
    """Issue 13 with two finished attempts and the usage records of :data:`_RECORDS`."""
    store = InMemoryStore()
    store.save_task(Task(id="t-GH-13", organization_id="o-1", project_id="p-1", title="Prices"))
    for index, attempt_id in enumerate(("a-1", "a-2")):
        begun = _START + timedelta(hours=index)
        ended = begun + timedelta(minutes=30)
        store.save_attempt(
            Attempt(id=attempt_id, task_id="t-GH-13", status="completed", started_at=begun, ended_at=ended)
        )
    for index, (attempt_id, payload) in enumerate(_RECORDS):
        at = _START + timedelta(minutes=10 * index)
        store.append_event(
            Event(
                id=f"ev-{index}",
                event_type="session.usage",
                organization_id="o-1",
                project_id="p-1",
                task_id="t-GH-13",
                attempt_id=attempt_id,
                source="dev-org",
                occurred_at=at,
                recorded_at=at,
                payload=payload,
            )
        )
    return store


def _hold(monkeypatch: pytest.MonkeyPatch) -> None:
    """The board knows issue 13 and the log is :func:`_store`."""
    issue = BoardIssue(external_id="13", title="Prices", labels=frozenset({"type:slice"}))
    store = _store()
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setattr(show_gather, "_issue", lambda _repo, _number: issue)
    monkeypatch.setattr(show_gather, "_issue_of", lambda _number: issue)
    monkeypatch.setattr(show_gather, "_store", lambda: store)
    monkeypatch.setattr(
        show_command,
        "_board_or_graph",
        lambda _repo, _n: ({"schema": "dev-org.issue.v1", "issue": 13}, False),
    )
    monkeypatch.setattr(board_wiring, "show_pull_requests", object)


def _phase_rows(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """The ``phase`` rows ``dev-org show 13`` prints, in order."""
    assert cli.main(["show", "13"]) == 0
    return [line for line in capsys.readouterr().out.splitlines() if line.startswith("phase ")]


def test_show_prints_one_claimed_cost_row_for_each_phase_that_recorded_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the work row sums both attempts' work sessions; the fix row is its own."""
    _hold(monkeypatch)
    rows = _phase_rows(capsys)
    assert rows[0] == "phase    work: 40k tokens (claimed), USD 0.12 (claimed)"
    assert rows[1] == "phase    fix: 5k tokens (claimed), USD 0.02 (claimed)"


def test_a_phase_without_a_usage_record_reads_unknown_never_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: review and unstick recorded nothing, so they read ``unknown`` and no figure."""
    _hold(monkeypatch)
    rows = _phase_rows(capsys)
    assert rows[2:] == ["phase    review: unknown", "phase    unstick: unknown"]
    assert not any(" 0 " in row or "0.00" in row for row in rows)


def test_show_json_carries_the_phase_rows_as_an_added_list(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: ``cost_by_phase`` holds the same rows; the object's other fields stay."""
    _hold(monkeypatch)
    assert cli.main(["show", "13", "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert (shown["schema"], shown["issue"], shown["used_tokens"]) == ("dev-org.issue.v1", 13, 15_000)
    assert shown["cost_by_phase"] == [
        {"phase": "work", "tokens": 40_000, "money": [{"currency": "USD", "amount": "0.12"}]},
        {"phase": "fix", "tokens": 5_000, "money": [{"currency": "USD", "amount": "0.02"}]},
        {"phase": "review", "tokens": None, "money": None},
        {"phase": "unstick", "tokens": None, "money": None},
    ]


def test_a_record_without_a_phase_gets_its_own_unnamed_row() -> None:
    """A usage record that names no phase is counted under ``unnamed``, after the four phases."""
    unnamed = Event(
        id="ev-unnamed",
        event_type="session.usage",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-GH-13",
        attempt_id="a-1",
        source="dev-org",
        occurred_at=_START,
        recorded_at=_START,
        payload={"tokens_in": 10, "tokens_out": 0},
    )
    costs = show_phase_cost.phase_costs([unnamed])
    assert [cost.phase for cost in costs] == [*show_phase_cost.PHASES, "unnamed"]
    assert show_phase_cost.phase_text(costs[-1]) == "unnamed: 10 tokens (claimed), money unknown"
