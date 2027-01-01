"""``flow`` prints line 1 and then its six rows in the order of CLI-R38 (issue #6411).

Each test hands the real ``flow`` command a made-up log in memory and reads
what it prints: line 1 counts the merges and gives the lead time, the six rows
``now``, ``lead time``, ``at once``, ``conflicts``, ``checks`` and ``stuck``
follow in that order, a measure with nothing to measure reads ``unknown``, and
``--since`` reaches back past local midnight.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import flow as flow_cmd
from dev_org.foundation.state.models import Attempt, Event, Task
from dev_org.foundation.state.store import InMemoryStore

if TYPE_CHECKING:
    import pytest

    Patch = pytest.MonkeyPatch
    Out = pytest.CaptureFixture[str]

SIX_ROWS = ["now", "lead time", "at once", "conflicts", "checks", "stuck"]


def _merge_event(at: datetime) -> Event:
    return Event(
        id=f"ev-merged-{at.isoformat()}",
        event_type="pr.merged",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-1",
        source="gateway",
        occurred_at=at,
        recorded_at=at,
        payload={"pr": 22},
    )


def _one_merged_delivery(merged_at: datetime) -> InMemoryStore:
    """A log of one delivery: ordered 20 minutes before it merged."""
    store = InMemoryStore()
    ordered = merged_at - timedelta(minutes=20)
    store.save_task(
        Task(
            id="t-1",
            organization_id="o-1",
            project_id="p-1",
            external_id="GH-11",
            title="one delivery",
            priority="P1",
            status="Completed",
            created_at=ordered,
        )
    )
    store.save_attempt(
        Attempt(id="a-1", task_id="t-1", status="completed", started_at=ordered, ended_at=merged_at)
    )
    store.append_event(_merge_event(merged_at))
    return store


def _run_flow(monkeypatch: Patch, capsys: Out, store: InMemoryStore, since: str | None = None) -> list[str]:
    """What ``dev-org flow`` prints for ``store``, line by line."""

    def give_store(*, read_only: bool) -> InMemoryStore:
        del read_only
        return store

    monkeypatch.setattr("dev_org.entries.cli.durable_store.open_store", give_store)
    args = argparse.Namespace(json=False, stages=False, since=since)
    assert flow_cmd.flow(args) == int(cli_shell.Exit.OK)
    return capsys.readouterr().out.splitlines()


def _row_names(lines: list[str]) -> list[str]:
    """The name each of the six rows after line 1 starts with."""
    return [next((name for name in SIX_ROWS if line.startswith(name)), line) for line in lines[1:7]]


def test_one_merged_delivery_prints_line_one_and_the_six_rows_in_order(
    monkeypatch: Patch, capsys: Out
) -> None:
    """AC1: line 1 counts the merge with its lead time; the six rows follow in order."""
    merged_at = datetime.now(UTC) - timedelta(seconds=5)
    lines = _run_flow(monkeypatch, capsys, _one_merged_delivery(merged_at), since="1h")
    assert lines[0].startswith("1 merged since ")
    assert lines[0].endswith("lead time 1200s")
    assert _row_names(lines) == SIX_ROWS
    assert lines[2].split() == ["lead", "time", "1200s"]


def test_a_log_with_no_merge_and_no_check_reads_unknown_never_zero(monkeypatch: Patch, capsys: Out) -> None:
    """AC2: ``lead time`` and ``checks`` read ``unknown`` when nothing measures them."""
    lines = _run_flow(monkeypatch, capsys, InMemoryStore())
    assert lines[0] == "0 merged today, lead time unknown"
    rows = dict(zip(SIX_ROWS, lines[1:7], strict=True))
    assert rows["lead time"].split()[2:] == ["unknown"]
    assert rows["checks"].split()[1] == "unknown,"
    assert "0s" not in rows["lead time"] + rows["checks"]


def test_since_reaches_back_past_midnight_to_count_yesterdays_merge(monkeypatch: Patch, capsys: Out) -> None:
    """AC3: a merge from the day before counts with ``--since``, and not by default."""
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = midnight - timedelta(hours=3)
    by_default = _run_flow(monkeypatch, capsys, _one_merged_delivery(yesterday))
    assert by_default[0].startswith("0 merged today")
    reaching_back = _run_flow(monkeypatch, capsys, _one_merged_delivery(yesterday), since="2d")
    assert reaching_back[0].startswith("1 merged since ")
